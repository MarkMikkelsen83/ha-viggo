# Viggo for Home Assistant

Uofficiel integration til skoleplatformen **[Viggo](https://viggo.dk)** (`<skole>.viggo.dk`).
Log ind som forælder og få dine børns skema, lektier, fravær, klassens opslagstavle/forum og
dine beskeder som sensorer og kalendere i Home Assistant.

> Ikke tilknyttet Viggo / KOMiT. Integrationen læser de samme sider, som du ser i browseren,
> og kan gå i stykker, hvis Viggo ændrer dem. Beskeder åbnes aldrig, så de bliver ikke markeret som læst.

## Installation (HACS)

1. HACS → ⋮ → **Brugerdefinerede repositories** → tilføj `https://github.com/MarkMikkelsen83/ha-viggo` som *Integration*.
2. Installér **Viggo** og genstart Home Assistant.
3. Indstillinger → Enheder & tjenester → **Tilføj integration** → *Viggo*.
4. Indtast skolens adresse (fx `minskole` eller `minskole.viggo.dk`), din e-mail og adgangskode.
5. Viggo sender en bekræftelseskode på e-mail første gang – indtast den. Herefter husker Viggo enheden.

Børn, klassetrin og klasserum findes automatisk ud fra det login, der bruges.

## Entiteter

Pr. barn (enhed *Viggo &lt;fornavn&gt;*):

| Entitet | Tilstand | Vigtige attributter |
|---|---|---|
| Fag nu | Faget lige nu / Frikvarter / Fri | lærer, initialer, lokale, fra/til, næste fag |
| Skema i dag | `08:30–14:05` / Fri | alle timer med lærer og noter |
| Næste skoledag | `08:30–14:05` | dato, timer |
| Fri i dag | tidspunkt (timestamp) | – |
| Lektier denne uge / næste uge / sidste uge | antal | lektier, aftaler, indhold i timerne |
| Fravær | antal | fordeling pr. årsag, de 10 seneste |
| Opslagstavle | nyeste opslag | de 5 nyeste opslag med tekst |
| Klasse-forum | nyeste tråd | de 10 nyeste tråde |
| Fødselsdag i klassen | navne / Ingen | klassekammerater med fødselsdag i dag |
| Skema (kalender) | – | alle timer som kalenderbegivenheder |
| Lektier (to-do) | antal ikke gennemført | afkrydsning markerer lektien som gennemført **i Viggo** |
| Nyt fra skolen (hændelse) | – | `ny_lektie`, `nyt_opslag`, `ny_traad`, `nyt_fravaer` |

For kontoen: **Ulæste beskeder** (antal + de 10 nyeste), **Begivenheder** (forsidens "Dine begivenheder")
og hændelsen **Nyt i Viggo** (`ny_besked`, `ny_begivenhed`) – brug hændelserne som triggere i automationer.

## Indstillinger

Under integrationens *Konfigurér*: opdateringsinterval (5–240 min) og om fravær og klasserum skal hentes.
Når Viggo beder om en ny kode, viser Home Assistant "Genkonfiguration påkrævet" – tryk **Send**, og indtast koden fra e-mailen.

Data hentes hvert 15. minut; fravær og klasserum en gang i timen.

## Tip: recorder

Uge-, fravær- og klasserumssensorer har store attributter. Udelad dem fra historikken:

```yaml
recorder:
  exclude:
    entity_globs:
      - sensor.viggo_*_week
      - sensor.viggo_*_class_*
      - sensor.viggo_*_absence
```

---

### English

Unofficial Home Assistant integration for the Danish school platform Viggo. Log in as a parent
(school address, e-mail, password, then the e-mail verification code) to get per-child schedule,
homework (last/this/next week), absence, class bulletin board and forum, plus unread messages.
Install via HACS as a custom repository.
