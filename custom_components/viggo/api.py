"""Klient til Viggo (forældre-login på <skole>.viggo.dk).

Viggo har ikke et offentligt API til forældre, så klienten logger ind som en browser
og læser HTML-siderne for skema, lektier og beskeder. Den åbner aldrig selve
beskederne, så de bliver ikke markeret som læst.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import aiohttp

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "maj", "jun", "jul", "aug", "sep", "okt", "nov", "dec"])}

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "da-DK,da;q=0.9,en;q=0.8",
}


class ViggoError(Exception):
    """Generel fejl fra Viggo."""


class ViggoAuthError(ViggoError):
    """Forkert brugernavn eller adgangskode."""


class ViggoTwoFactorRequired(ViggoError):
    """Viggo kræver en bekræftelseskode (sendt på e-mail)."""


def school_host(value: str) -> str:
    """'minskole', 'https://minskole.viggo.dk/' → 'minskole'."""
    v = value.strip().lower()
    v = re.sub(r"^https?://", "", v).split("/")[0]
    v = re.sub(r"\.viggo\.dk$", "", v)
    if not re.fullmatch(r"[a-z0-9-]+", v):
        raise ValueError("ugyldig skoleadresse")
    return v


def _text(fragment: str) -> str:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", fragment, flags=re.S)
    t = re.sub(r"<br\s*/?>|</p>|</li>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t)
    t = re.sub(r"[ \t ]+", " ", t)
    t = re.sub(r"\s*\n\s*", "\n", t)
    return t.strip()


def _varighed(txt: str) -> str:
    """'1 Dage og 16 Timer 0  minutter' → '1 d 16 t'."""
    n = [int(x) for x in re.findall(r"\d+", txt)]
    if len(n) != 3:
        return txt
    parts = [f"{n[0]} d" if n[0] else "", f"{n[1]} t" if n[1] else "", f"{n[2]} min" if n[2] else ""]
    return " ".join(p for p in parts if p) or "0 min"


@dataclass
class Lesson:
    id: str
    title: str
    start: datetime
    end: datetime
    room: str = ""
    note: str = ""
    teachers: list[str] = field(default_factory=list)

    @property
    def initials(self) -> str:
        """'Matematik 7kl DD' → 'DD'."""
        m = re.search(r"\d+\.?\s*kl\.?\s+([A-ZÆØÅ]{1,4}(?:\s*/\s*[A-ZÆØÅ]{1,4})*)\s*$", self.title)
        return m.group(1) if m else ""


@dataclass
class Homework:
    id: str
    day: date
    subject: str
    time: str
    text: str
    done: bool


@dataclass
class Message:
    id: int
    sender: str
    subject: str
    preview: str
    received: str
    unread: bool


@dataclass
class Absence:
    start: datetime
    end: datetime
    reason: str
    kind: str
    lesson: str
    registered_by: str
    duration: str = ""


@dataclass
class Thread:
    id: int
    author: str
    posted: str
    subject: str
    preview: str
    replies: int


@dataclass
class Post:
    author: str
    posted: str
    title: str
    text: str


@dataclass
class Room:
    id: str
    name: str
    threads: list[Thread] = field(default_factory=list)   # Forum
    board: list[Post] = field(default_factory=list)       # Opslagstavle


@dataclass
class Event:
    id: str
    title: str
    start: datetime | None
    end: datetime | None
    text: str = ""


@dataclass
class Child:
    id: str
    name: str
    image: str = ""
    lessons: list[Lesson] = field(default_factory=list)
    homework: list[Homework] = field(default_factory=list)
    absences: list[Absence] = field(default_factory=list)
    absence_summary: dict[str, int] = field(default_factory=dict)
    room: Room | None = None
    classmates: dict[str, str] = field(default_factory=dict)   # bruger-id → navn
    class_name: str = ""

    @property
    def grade(self) -> str:
        """Klassetrin udledt af skemaet ('Dansk 7kl MN' → '7')."""
        found: dict[str, int] = {}
        for l in self.lessons:
            m = re.search(r"(\d+)\.?\s*(?:kl\b|klasse)", l.title)
            if m:
                found[m.group(1)] = found.get(m.group(1), 0) + 1
        return max(found, key=found.get) if found else ""

    @property
    def first_name(self) -> str:
        return self.name.split()[0] if self.name else self.id


class ViggoClient:
    def __init__(self, session: aiohttp.ClientSession, school: str, username: str,
                 password: str, fingerprint: str) -> None:
        self._s = session
        self.school = school
        self.base = f"https://{school}.viggo.dk"
        self._user = username
        self._pw = password
        self._fp = fingerprint
        self._twofa_form: dict[str, str] | None = None
        self._inbox_id: str | None = None

    async def _get(self, path: str) -> tuple[str, str]:
        async with self._s.get(self.base + path, headers=HEADERS) as r:
            r.raise_for_status()
            return str(r.url), await r.text()

    async def _post(self, path: str, data: dict, extra: dict | None = None) -> tuple[str, str]:
        h = {**HEADERS, "Origin": self.base, "Referer": self.base + "/Basic/Account/Login", **(extra or {})}
        async with self._s.post(self.base + path, data=data, headers=h) as r:
            r.raise_for_status()
            return str(r.url), await r.text()

    async def _put(self, path: str) -> int:
        h = {**HEADERS, "X-Requested-With": "XMLHttpRequest", "Referer": self.base + "/Basic/HomeworkAndAssignment"}
        async with self._s.put(self.base + path, headers=h, allow_redirects=False) as r:
            return r.status

    # ---------- login ----------
    async def login(self) -> None:
        """Logger ind. Rejser ViggoTwoFactorRequired hvis Viggo sender en kode."""
        await self._get("/Basic/Account/Login")
        url, page = await self._post("/Basic/Account/Login", {
            "UserName": self._user, "Password": self._pw,
            "returnUrl": "/", "fingerprint": self._fp,
        })
        if "TwoFactor" in url:
            inputs = dict(re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', page))
            self._twofa_form = {k: html.unescape(inputs[k]) for k in
                                ("UserName", "Fingerprint", "returnUrl", "UserId", "__RequestVerificationToken")
                                if k in inputs}
            raise ViggoTwoFactorRequired
        if "/Account/Login" in url:
            notice = re.search(r"viggo\.notice\('error',\"([^\"]+)\"", page)
            raise ViggoAuthError(notice.group(1) if notice else "login afvist")

    async def verify_code(self, code: str) -> None:
        if not self._twofa_form:
            raise ViggoError("ingen kode-forespørgsel i gang")
        data = {**self._twofa_form, "VerificationCode": code.strip()}
        _, body = await self._post("/Basic/Account/TwoFactorVerification", data,
                                   {"X-Requested-With": "XMLHttpRequest"})
        if "/Basic/Home" not in body:
            raise ViggoAuthError("koden blev ikke godkendt")
        self._twofa_form = None

    async def _page(self, path: str) -> str:
        """Hent side; log ind igen hvis sessionen er udløbet."""
        url, page = await self._get(path)
        if "/Account/Login" in url or "unknown-user" in page[:20000] and 'name="Password"' in page:
            await self.login()
            url, page = await self._get(path)
            if "/Account/Login" in url:
                raise ViggoAuthError("kunne ikke logge ind igen")
        return page

    # ---------- data ----------
    async def children(self) -> list[Child]:
        page = await self._page("/Basic/ScheduleAndCalendar/Relations")
        out, seen = [], set()
        for m in re.finditer(
                r'Relations/\?userId=(\d+)&(?:amp;)?ajax=1[^"]*"[^>]*>\s*<img src="([^"]*)"[^>]*>\s*<div>([^<]+)</div>', page):
            uid = m.group(1)
            if uid in seen:
                continue
            seen.add(uid)
            out.append(Child(id=uid, name=html.unescape(m.group(3)).strip(), image=m.group(2)))
        return out

    async def lessons(self, child_id: str, start: date) -> list[Lesson]:
        """Skema fra ugen med 'start' (Viggo returnerer typisk 1-2 uger)."""
        page = await self._page(
            f"/Basic/ScheduleAndCalendar/Relations/?userId={child_id}&view=List&ajax=1&date={start.isoformat()}")
        out = []
        for block in page.split('<li class=" ')[1:]:
            mid = re.search(r'event-extra-id-(\d+)', block)
            tm = re.search(r'(\d+)\. (\w+) (\d{4}) (\d\d):(\d\d) - (\d+)\. (\w+) (\d{4}) (\d\d):(\d\d)', block)
            if not mid or not tm:
                continue
            g = tm.groups()
            try:
                s = datetime(int(g[2]), MONTHS[g[1][:3].lower()], int(g[0]), int(g[3]), int(g[4]))
                e = datetime(int(g[7]), MONTHS[g[6][:3].lower()], int(g[5]), int(g[8]), int(g[9]))
            except (KeyError, ValueError):
                continue
            title = re.search(r'<strong>(.*?)</strong>', block, re.S)
            room = re.search(r'flaticon-door"></i>\s*(.*?)\)\s*</small>', block, re.S)
            desc = re.search(r'<div class="desc">(.*?)</div>\s*<div class="info-btn">', block, re.S)
            out.append(Lesson(
                id=mid.group(1), title=_text(title.group(1)) if title else "",
                start=s, end=e, room=_text(room.group(1)) if room else "",
                note=_text(desc.group(1)) if desc else ""))
        return out

    async def homework(self, start: date) -> dict[str, list[Homework]]:
        """Lektier for alle børn, 2 uger fra 'start'. Nøgle = barnets id."""
        page = await self._page(f"/Basic/HomeworkAndAssignment/?date={start.isoformat()}&ajax=1")
        yr = re.search(r'homework-dates">\s*\d+\. \w+ (\d{4})', page)
        year = int(yr.group(1)) if yr else start.year
        out: dict[str, list[Homework]] = {}
        for ublock in page.split('<div class="user">')[1:]:
            uid = re.search(r'/Basic/Users/Details/(\d+)', ublock)
            if not uid:
                continue
            items = out.setdefault(uid.group(1), [])
            heads = list(re.finditer(r'<p><span>[^<]*</span>\s*<small>(\d+)\. (\w+)</small></p>', ublock))
            for i, dm in enumerate(heads):
                dblock = ublock[dm.end():heads[i + 1].start() if i + 1 < len(heads) else len(ublock)]
                mon = MONTHS.get(dm.group(2)[:3].lower())
                if not mon:
                    continue
                y = year + 1 if mon < start.month - 6 else year
                day = date(y, mon, int(dm.group(1)))
                for hb in dblock.split('flaticon-homework')[1:]:
                    hid = re.search(r'HomeworkAndAssignment/Details/(\d+)', hb)
                    subj = re.search(r'<strong>(.*?)</strong>', hb, re.S)
                    tm = re.search(r'<p>\s*([\d:]+\s*-\s*[\d:]+)', hb)
                    body = re.search(r'<div class="content">(.*?)</div></div>', hb, re.S)
                    done = re.search(r'ajax-toggle (on|off)', hb)
                    items.append(Homework(
                        id=hid.group(1) if hid else "", day=day,
                        subject=_text(subj.group(1)) if subj else "",
                        time=re.sub(r"\s+", "", tm.group(1)) if tm else "",
                        text=_text(body.group(1)) if body else "",
                        done=bool(done and done.group(1) == "on")))
        return out

    async def set_homework_done(self, homework_id: str, done: bool) -> None:
        """Markér en lektie som gennemført (eller ikke) i Viggo – samme kald som knappen på siden."""
        path = f"/Basic/HomeworkAndAssignment/SaveStatusChange/{homework_id}?status={'1' if done else '0'}"
        status = await self._put(path)
        if status in (301, 302, 401, 403):
            await self.login()
            status = await self._put(path)
        if status >= 300:
            raise ViggoError(f"Viggo afviste ændringen ({status})")

    async def class_members(self, event_id: str, grade: str) -> tuple[str, dict[str, str]]:
        """Klassen (gruppen) på en time og dens elever: (gruppenavn, {bruger-id: navn})."""
        page = await self._page(f"/Shared/Events/Details/{event_id}?ajax=1")
        best = ("", {})
        for g in re.finditer(r'<li>\s*<i class="flaticon-group"></i>\s*<div><strong>(.*?)</strong>.*?<ol[^>]*>(.*?)</ol>', page, re.S):
            name = _text(g.group(1))
            members = {}
            for li in g.group(2).split("<li>")[1:]:
                uid = re.search(r"/users/(\d+)/", li)
                nm = re.search(r'<p class="hinted">(.*?)</p>', li, re.S)
                if uid and nm:
                    members[uid.group(1)] = re.sub(r"\s+", " ", _text(nm.group(1)))
            is_class = bool(grade) and re.search(rf"(?<!\d){grade}\.?\s*kl", name)
            if is_class or len(members) > len(best[1]):
                best = (name, members)
                if is_class:
                    break
        return best

    async def home_widget(self) -> tuple[list[Event], list[tuple[str, str]]]:
        """Forsidens 'Dine begivenheder' + dagens fødselsdage [(bruger-id, navn)]."""
        page = await self._page("/Calendar/Event/HomeWidget?show=40")
        events: list[Event] = []
        ul = re.search(r'<ul class="list-events[^"]*">(.*?)</ul>', page, re.S)
        for li in (ul.group(1) if ul else "").split("<li")[1:]:
            if 'class="empty"' in li[:40]:
                continue
            eid = re.search(r"Events/Details/(?:\?id=)?(\d+)", li)
            title = re.search(r"<strong>(.*?)</strong>", li, re.S) or re.search(r"<a[^>]*>(.*?)</a>", li, re.S)
            tm = re.search(r'(\d+)\. (\w+) (\d{4}) (\d\d):(\d\d)(?: - (\d+)\. (\w+) (\d{4}) (\d\d):(\d\d))?', li)
            st = en = None
            if tm:
                g = tm.groups()
                try:
                    st = datetime(int(g[2]), MONTHS[g[1][:3].lower()], int(g[0]), int(g[3]), int(g[4]))
                    if g[5]:
                        en = datetime(int(g[7]), MONTHS[g[6][:3].lower()], int(g[5]), int(g[8]), int(g[9]))
                except (KeyError, ValueError):
                    pass
            events.append(Event(id=eid.group(1) if eid else "", title=_text(title.group(1)) if title else _text(li)[:80],
                                start=st, end=en, text=_text(li)[:500]))
        bdays = []
        bl = re.search(r'<ul class="list-birthdays[^"]*">(.*?)</ul>', page, re.S)
        for m in re.finditer(r'Users/Details/(\d+)"[^>]*>(.*?)</a>', bl.group(1) if bl else "", re.S):
            bdays.append((m.group(1), re.sub(r"\s+", " ", _text(m.group(2)))))
        return events, bdays

    async def teachers(self, event_id: str) -> list[str]:
        """Lærer(e) på en time: 'Brugere'-listen på detaljesiden."""
        page = await self._page(f"/Shared/Events/Details/{event_id}?ajax=1")
        ul = re.search(r'<ul class="list-icons medium users"[^>]*>(.*?)</ul>', page, re.S)
        if not ul:
            return []
        return [_text(n) for n in re.findall(r'<p class="hinted">(.*?)</p>', ul.group(1), re.S)]

    async def _inbox(self) -> str:
        if self._inbox_id is None:
            page = await self._page("/Basic/Message/Inbox")
            m = re.search(r"Message/Folders?/\{id=(\d+)\}", page) or re.search(r"Message/Folder/(\d+)", page)
            self._inbox_id = m.group(1) if m else "8"
        return self._inbox_id

    async def absences(self, child_id: str) -> tuple[list[Absence], dict[str, int]]:
        """Fravær for et barn (nyeste først) + fordeling pr. årsag."""
        page = await self._page(f"/Basic/Users/AbsenceDetails/{child_id}?ajax=1")
        out: list[Absence] = []
        heads = list(re.finditer(r'<h5><i class="flaticon-users-absence"></i>\s*(.*?)</h5>', page, re.S))
        for i, hm in enumerate(heads):
            reason = _text(hm.group(1))
            block = page[hm.end():heads[i + 1].start() if i + 1 < len(heads) else len(page)]
            for li in block.split("<li>")[1:]:
                tm = re.search(r'(\d+)\. (\w+) (\d{4}) (\d\d):(\d\d) til (\d+)\. (\w+) (\d{4}) (\d\d):(\d\d)', li)
                if not tm:
                    continue
                g = tm.groups()
                try:
                    st = datetime(int(g[2]), MONTHS[g[1][:3].lower()], int(g[0]), int(g[3]), int(g[4]))
                    en = datetime(int(g[7]), MONTHS[g[6][:3].lower()], int(g[5]), int(g[8]), int(g[9]))
                except (KeyError, ValueError):
                    continue
                kind = re.search(r"<strong>(.*?)</strong>", li, re.S)
                em = re.search(r"<em>(.*?)</em>", li, re.S)
                reg = re.search(r"<hr\s*/?>\s*(.*?)</div>", li, re.S)
                dur = re.search(r'class="hint">\s*(\d+ Dage og \d+ Timer \d+\s+minutter)', li)
                out.append(Absence(start=st, end=en, reason=reason,
                                   kind=_text(kind.group(1)) if kind else "",
                                   lesson=_text(em.group(1)) if em else "",
                                   registered_by=_text(reg.group(1)) if reg else "",
                                   duration=_varighed(dur.group(1)) if dur else ""))
        out.sort(key=lambda a: a.start, reverse=True)
        summary: dict[str, int] = {}
        for a in out:
            summary[a.reason] = summary.get(a.reason, 0) + 1
        return out, summary

    async def rooms(self) -> list[Room]:
        page = await self._page("/Basic/Rooms")
        out, seen = [], set()
        for m in re.finditer(r'href="/Basic/Rooms/Index/(\d+)\?"[^>]*>(.*?)</a>', page, re.S):
            if m.group(1) not in seen:
                seen.add(m.group(1))
                out.append(Room(id=m.group(1), name=_text(m.group(2))))
        return out

    async def room_board(self, room_id: str) -> list[Post]:
        """Opslagstavlen i et rum (nyeste først)."""
        page = await self._page(f"/Basic/Rooms/FrontPageBoard?id={room_id}&GetAllRooms=False")
        ul = page.split('class="list-board', 1)
        out = []
        for li in (ul[1] if len(ul) > 1 else "").split("<li")[1:]:
            who = re.search(r'Users/Details/\d+"[^>]*>(.*?)<small>(.*?)</small>', li, re.S)
            title = re.search(r"<strong>(.*?)</strong>", li, re.S)
            body = re.search(r'<div class="content">(.*?)</div></div>', li, re.S)
            if not (who or title):
                continue
            out.append(Post(author=_text(who.group(1)) if who else "",
                            posted=_text(who.group(2)) if who else "",
                            title=_text(title.group(1)) if title else "",
                            text=_text(body.group(1)) if body else ""))
        return out

    async def room_threads(self, room_id: str) -> list[Thread]:
        page = await self._page(f"/Basic/Rooms/Index/{room_id}?ajax=1&tab=Forum")
        out = []
        for li in page.split('<li class="')[1:]:
            rid = re.search(r"rowid=(\d+)", li)
            if not rid:
                continue
            who = re.search(r"<p>(.*?)<small[^>]*>(.*?)</small></p>", li, re.S)
            subj = re.search(r"<strong>(.*?)</strong>", li, re.S)
            prev = re.search(r"</p>\s*<small>(.*?)</small>", li, re.S)
            ans = re.search(r'data-answeramount="(\d+)"', li)
            out.append(Thread(id=int(rid.group(1)),
                              author=_text(who.group(1)) if who else "",
                              posted=_text(who.group(2)) if who else "",
                              subject=_text(subj.group(1)) if subj else "",
                              preview=_text(prev.group(1)) if prev else "",
                              replies=int(ans.group(1)) if ans else 0))
        return out

    async def messages(self) -> list[Message]:
        page = await self._page(f"/Basic/Message/Folder/{await self._inbox()}?ajax=1")
        out = []
        for block in page.split('<li id="tree-item-message-id-')[1:]:
            mid = re.match(r'(\d+)', block)
            a = re.search(r'<a href="/Basic/Message/Details/[^"]*"[^>]*>(.*?)</a>', block, re.S)
            if not mid or not a:
                continue
            inner = a.group(1)
            sender = re.search(r'<div><div>(.*?)</div><small>(.*?)</small>', inner, re.S)
            subj = re.search(r'<div class="h"[^>]*>(.*?)</div>', inner, re.S)
            prev = re.search(r'<div class="h"[^>]*>.*?</div>\s*<div>(.*?)</div>', inner, re.S)
            out.append(Message(
                id=int(mid.group(1)),
                sender=_text(sender.group(1)) if sender else "",
                received=_text(sender.group(2)) if sender else "",
                subject=_text(subj.group(1)) if subj else "",
                preview=(_text(prev.group(1)) if prev else "")[:200],
                unread="/Message/NotRead/" not in block))
        return out


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())
