"""The text each rule in reference.py rests on.

`official`: the text of the organiser's own regulations for that season was read and says what
reference.py says. A rule without an entry here must be listed as an assumption there. Only facts are
recorded, never the text itself.

Where the exact edition could not be read, the note says so. If the neighbouring editions make the
rule likely but do not prove it, the status is `secondary`.
"""

from dataclasses import dataclass
from datetime import date
from typing import Final

CHECKED_ON: Final = date(2026, 12, 26)
_LATER: Final = date(2026, 12, 28)  # when the rules without another basis than Wikipedia were looked up again
_ARCHIVE: Final = "https://web.archive.org/web/"


@dataclass(frozen=True)
class RuleEvidence:
    status: str  # 'official' or 'secondary'
    url: str
    edition: str
    note: str | None = None
    checked_on: date = CHECKED_ON


# (competition, start year, stage key) -> rule -> evidence
_Evidence = dict[tuple[str, int, str], dict[str, RuleEvidence]]

_TABLE_RULES: Final = ("format", "points", "tiebreakers", "head_to_head_timing", "outcomes")


def _all(evidence: RuleEvidence, *rules: str) -> dict[str, RuleEvidence]:
    return dict.fromkeys(rules, evidence)


# ---- Premier League: rules C.1 to C.17 of each season's handbook ----

_PL_OLD = "https://resources.premierleague.com/premierleague/document/"
_PL_NEW = "https://resources.premierleague.pulselive.com/premierleague/document/"
_PL_HANDBOOKS: Final = {
    2020: (_PL_OLD + "2021/04/07/6ebff069-a7ee-415d-afbd-15878b6d33b2/2020-21-PL-Handbook-240321.pdf", "24 March 2021"),
    2021: (
        _PL_OLD + "2021/11/15/30bc89cd-6be5-45ea-a5bf-53337c2b6c65/PL_Handbook_2021_22_DIGITAL_11.11.21.pdf",
        "11 November 2021",
    ),
    2022: (
        _PL_OLD + "2022/08/17/41833320-bac0-4aa1-966e-b07c65267dbe/PL_Handbook_2022-23_DIGITAL_17.08.pdf",
        "17 August 2022",
    ),
    2023: (
        _PL_OLD + "2023/08/31/132475d9-6ce7-48f3-b168-0d9f234c995a/PL_Handbook_2023-24_DIGITAL_29.08.23.pdf",
        "29 August 2023",
    ),
    2024: (
        _PL_NEW + "2024/12/11/e9aa1b9e-a7d5-4788-8afe-6e07b8a5f5fc/"
        "TM1603-PL_Handbook-and-Collateral-2024-25_11.12_DIGITAL.pdf",
        "11 December 2024",
    ),
    2025: (_PL_NEW + "2025/10/22/c03ebde8-8b59-4822-9f3b-bd42ed587f92/PL_Handbook_25-26_07.10.pdf", "7 October 2025"),
}
_PL_NOTE = (
    "Clubs level on points, goal difference and goals share a position. Head-to-head applies only after the last "
    "match, and only if the title, relegation or a European place depends on it"
)


def _premier_league() -> _Evidence:
    return {
        ("premier-league", year, "regular-season"): _all(
            RuleEvidence("official", url, f"Premier League Handbook, version of {version}", _PL_NOTE), *_TABLE_RULES
        )
        for year, (url, version) in _PL_HANDBOOKS.items()
    }


# ---- Bundesliga: section 2 of the DFL's standing match regulations ----

_DFL = "https://media.dfl.de/sites/2/"
_BUNDESLIGA_EDITIONS: Final = {
    2020: ("2020/05/Spielordnung-SpOL-2020-05-16-Stand.pdf", "16 May 2020"),
    2021: ("2020/05/Spielordnung-SpOL-2020-05-16-Stand.pdf", "16 May 2020"),
    2022: ("2022/12/Spielordnung-SpOL-2022-11-18-Stand.pdf", "18 November 2022"),
    2023: ("2023/12/Spielordnung-SpOL-2023-12-12-Stand.pdf", "12 December 2023"),
    2024: ("2025/06/Spielordnung-SpOL-2025-05-29-Stand.pdf", "29 May 2025"),
    2025: ("2025/06/Spielordnung-SpOL-2025-05-29-Stand.pdf", "29 May 2025"),
}
_BUNDESLIGA_NOTE = (
    "Standing regulations, not one text per season. The editions of 2020, 2022, 2023, 2025 and 2026 have the same "
    "rules. Until both meetings are played, clubs level on goal difference and goals share a position"
)


def _bundesliga() -> _Evidence:
    return {
        ("bundesliga", year, "regular-season"): _all(
            RuleEvidence("official", _DFL + path, f"DFL Spielordnung (SpOL), version of {version}", _BUNDESLIGA_NOTE),
            *_TABLE_RULES,
        )
        for year, (path, version) in _BUNDESLIGA_EDITIONS.items()
    }


# ---- La Liga: RFEF competition rules ----

_RFEF = "https://rfef.es/sites/default/files/"
_LA_LIGA_NOTE = (
    "Two clubs level: goal difference in their two matches (the same as points there), then the whole season. The "
    "rules only define the final table; the order during the season is a convention"
)
_LA_LIGA_RULES: Final = {
    2021: ("pdf/circulares/primera_y_segunda_division.pdf", "RFEF circular 95: rules for 2021/22"),
    2022: (
        "pdf/circulares/Circular%20y%20NRBC%20Primera%20y%20Segunda%20Divisio%CC%81n.pdf",
        "RFEF circular 96: rules for 2022/23",
    ),
    2023: ("2023-06/20230627%20NRBC%20Primera%20y%20Segunda%20Divisio%CC%81n.pdf", "RFEF rules for 2023/24"),
    2024: ("pdf/circulares/1._83___NRBC.pdf", "RFEF circular 83: rules for 2024/25"),
    2025: ("pdf/circulares/98_con_anexos_20250624.pdf", "RFEF circular 98: rules for 2025/26"),
}


def _la_liga() -> _Evidence:
    found: _Evidence = {
        ("la-liga", year, "regular-season"): _all(
            RuleEvidence("official", _RFEF + path, edition, _LA_LIGA_NOTE),
            "format",
            "points",
            "tiebreakers",
            "outcomes",
        )
        for year, (path, edition) in _LA_LIGA_RULES.items()
    }
    path, edition = _LA_LIGA_RULES[2021]
    found["la-liga", 2020, "regular-season"] = _all(
        RuleEvidence(
            "secondary",
            _RFEF + path,
            edition,
            "The 2020/21 text for this division was not found. The next season's has the same format, points and "
            "relegation places, and the matches of 2020/21 fit the format",
            _LATER,
        ),
        "format",
        "points",
        "outcomes",
    ) | {
        "tiebreakers": RuleEvidence(
            "official",
            _RFEF + "pdf/normas_reguladoras_bases_competicion_segundab_tercera.pdf",
            "RFEF general regulations, article 201, as quoted in the 2020/21 rules of the lower divisions",
            "The 2020/21 text for this division was not found; article 201 applies to every league and is quoted with "
            "the same criteria in this division's rules of 2019/20 and 2021/22",
        )
    }
    return found


# ---- Serie A: the federation's internal rules, and its yearly decision on their article 51 ----

_NOIF: Final = {
    2019: ("https://figc.it/media/77514/tit3_noif_art_da47a70_01-02-2019.pdf", "1 February 2019"),
    2024: ("https://figc.it/media/241848/tit3_noif_art_da47a70_-19062024.pdf", "19 June 2024"),
}
_NOIF_NOTE = (
    "Standing rules, articles 49 and 51, not one text per season. The versions of 2019 and 2024 say the same: one "
    "group of 20 teams, places 18 to 20 relegated, three points for a win and one for a draw"
)

_SERIE_A_DECISIONS: Final = {
    2020: (
        "https://figc.it/media/124575/86-deroga-art-51-noif-classifica-avulsa-lnp-serie-a-stagione-sporti.pdf",
        "FIGC decision 86/A, 8 September 2020",
    ),
    2021: (
        "https://www.figc.it/media/143882/30-deroga-art-51-noif-classifica-avulsa-campionato-serie-a-ss-2021-_.pdf",
        "FIGC decision 30/A, 28 July 2021",
    ),
    2022: (
        "https://www.figc.it/media/173115/"
        "304-deroga-art-51-noif-determinazione-classifica-campionato-serie-a-ss-2022-2023.pdf",
        "FIGC decision 304/A, 30 June 2022",
    ),
    2023: (
        "https://figc.it/media/208461/"
        "23-deroga-art-51-noif-determinazione-classifica-campionato-serie-a-ss-2023-2024.pdf",
        "FIGC decision 23/A, 10 July 2023",
    ),
    2024: (
        "https://www.figc.it/media/233508/"
        "214-deroga-art-51-noif-determinazione-classifica-campionato-serie-a-ss-2024-2025.pdf",
        "FIGC decision 214/A for 2024/25",
    ),
    2025: (
        "https://figc.it/media/274515/"
        "331-deroga-art-51-noif-determinazione-classifica-campionato-serie-a-ss-2025-2026.pdf",
        "FIGC decision 331/A for 2025/26",
    ),
}
_SERIE_A_NOTE = "The decision only defines the final table; the order during the season is a convention"


def _serie_a() -> _Evidence:
    found: _Evidence = {}
    for year, (url, edition) in _SERIE_A_DECISIONS.items():
        rules_url, version = _NOIF[2019 if year < 2022 else 2024]
        standing = RuleEvidence("official", rules_url, f"FIGC NOIF, version of {version}", _NOIF_NOTE, _LATER)
        found["serie-a", year, "regular-season"] = _all(standing, "format", "points", "outcomes") | {
            "tiebreakers": RuleEvidence("official", url, edition, _SERIE_A_NOTE)
        }
    return found


# ---- Ligue 1: articles 511 to 518 ter of the LFP's yearly competition regulations ----

_LFP_OLD = "https://www.lfp.fr/-/media/Project/LFP/LFP/Documents/R%C3%A8glements/"
_LIGUE_1_NOTE = "Head-to-head applies once both matches between the clubs are played; until then the later criteria do"
_LIGUE_1_REGULATIONS: Final = {
    2020: (
        f"{_ARCHIVE}20211121235735/{_LFP_OLD}20_21_Reglement_Championnats_France_31_05.pdf"
        "?la=fr-FR&hash=A23E1B7EF2C29EF5C10EAE26D89C9A88",
        "2020/21, version of 31 May",
    ),
    2021: (
        f"{_ARCHIVE}20220516114105/{_LFP_OLD}21_22_Reglement_Championnats_France_06_05.pdf"
        "?la=fr-FR&hash=3E6D34F4417090D990DB4C6F8F5F1033",
        "2021/22, version of 6 May",
    ),
    2023: (
        "https://lfp.fr/assets/23_24_Reglement_Championnats_France_24_01_2024_e1dfafcabb.pdf",
        "2023/24, version of 24 January 2024",
    ),
    2024: (
        "https://lfp.fr/assets/24_25_Reglement_Competitions_05_08_2024_0ad0a93e52.pdf",
        "2024/25, version of 5 August 2024",
    ),
    2025: ("https://www.lfp.fr/assets/25_26_Reglement_Competitions_29_07_2024_5055b664e4.pdf", "2025/26"),
}


def _ligue_1() -> _Evidence:
    found: _Evidence = {
        ("ligue-1", year, "regular-season"): _all(
            RuleEvidence("official", url, f"LFP competition regulations {edition}", _LIGUE_1_NOTE), *_TABLE_RULES
        )
        for year, (url, edition) in _LIGUE_1_REGULATIONS.items()
    }
    url, edition = _LIGUE_1_REGULATIONS[2023]
    found["ligue-1", 2022, "regular-season"] = _all(
        RuleEvidence(
            "secondary",
            url,
            f"LFP competition regulations {edition}",
            "The 2022/23 edition was not found. The editions of 2021/22 and 2023/24 have the same criteria and "
            "points, and the matches of 2022/23 fit the format",
            _LATER,
        ),
        "format",
        "points",
        "tiebreakers",
        "head_to_head_timing",
    ) | {
        "outcomes": RuleEvidence(
            "official",
            "https://www.lfp.fr/assets/20210603_PV_AG_VDEF_950a98dc1e.pdf",
            "Minutes of the LFP general assembly, 3 June 2021",
            "Four clubs relegated after 2022/23 and none promoted through a play-off, to reach 18 clubs",
            _LATER,
        )
    }
    return found


# ---- UEFA Champions League ----

_UEFA_MAPS = "/https://documents.uefa.com/api/khub/maps/"
_UEFA_REGULATIONS: Final = {
    2021: f"{_ARCHIVE}20210916115610{_UEFA_MAPS}kiGfyNy~QdqNOjlK9fsgOw/attachments/ex4nKGu0567T8yFS4XlZxg/content",
    2022: f"{_ARCHIVE}20221102223232{_UEFA_MAPS}~DGFSuNEFVnuh8nI9r~Uzw/attachments/iwreZKMmnRZYY2~LIps56g/content",
    2023: f"{_ARCHIVE}20230902060904{_UEFA_MAPS}ezXk8Ad1iPRJ_Yr2J~fusQ/attachments/x1MprS_nXglZ~f5nF7YegQ/content",
    2024: f"{_ARCHIVE}20241210214638{_UEFA_MAPS}0wI_a8EkcYx57ZFHbGY~dQ/attachments/"
    "dOe9D5W0wzFYElvK3rGi4w-0wI_a8EkcYx57ZFHbGY~dQ/content",
    2025: f"{_ARCHIVE}20250911174633{_UEFA_MAPS}1dewT2NITNj_nBcX3kbINQ/attachments/"
    "ZNwD1mfsugz1wXhvTSEDhA-1dewT2NITNj_nBcX3kbINQ/content",
}
_UEFA_2020 = f"{_ARCHIVE}20201009063409/https://documents.uefa.com/reader/doYQqERk_RY8cYz72urIkw/"
_AWAY_GOALS_ABOLISHED = (
    "https://www.uefa.com/news-media/news/026a-1298aeb73a7a-5b64cb68d920-1000--abolition-of-the-away-goals-rule-in-all"
    "-uefa-club-competitions/"
)
_KNOCKOUT_RULES: Final = ("format", "legs", "away_goals", "extra_time_and_penalties", "neutral_venue")


def _champions_league() -> _Evidence:
    found: _Evidence = {}
    for year, url in _UEFA_REGULATIONS.items():
        edition = f"Regulations of the UEFA Champions League {year}/{year % 100 + 1}"
        ties = RuleEvidence("official", url, edition)
        knockout = ["round-of-16", "quarter-finals", "semi-finals", "final"]
        if year < 2024:
            table = RuleEvidence("official", url, edition, "Article 17 ranks clubs once the group is finished")
            found["champions-league", year, "group-stage"] = _all(table, "format", "points", "tiebreakers", "outcomes")
        else:
            table = RuleEvidence(
                "official",
                url,
                edition,
                "UEFA uses the criteria up to away wins during the phase, and the later ones once it is finished",
            )
            found["champions-league", year, "league-phase"] = _all(table, "format", "points", "tiebreakers", "outcomes")
            knockout.append("knockout-play-offs")
        for stage in knockout:
            found["champions-league", year, stage] = _all(ties, *_KNOCKOUT_RULES)
    found["champions-league", 2020, "group-stage"] = _all(
        RuleEvidence(
            "official",
            _UEFA_2020 + "KkZOvpKHwguR3nxAXYMMhQ",
            "Regulations of the UEFA Champions League 2020/21, article 16",
        ),
        "format",
        "points",
        "outcomes",
    ) | {
        "tiebreakers": RuleEvidence(
            "secondary",
            _UEFA_REGULATIONS[2021],
            "Regulations of the UEFA Champions League 2021/22, article 17",
            "The article of 2020/21 could not be read. The criteria are those of the next season, with the away goals "
            "that UEFA removed from them in June 2021",
            _LATER,
        )
    }
    neighbour = RuleEvidence(
        "secondary",
        _UEFA_REGULATIONS[2021],
        "Regulations of the UEFA Champions League 2021/22",
        "The article of 2020/21 could not be read. The next season has the same rounds, and the matches of 2020/21 fit",
        _LATER,
    )
    away_goals = RuleEvidence(
        "official",
        _AWAY_GOALS_ABOLISHED,
        "UEFA announcement, 24 June 2021",
        "The rule applied to two-legged ties up to 2020/21. The article itself could not be read",
    )
    for stage in ("round-of-16", "quarter-finals", "semi-finals"):
        found["champions-league", 2020, stage] = _all(neighbour, *_KNOCKOUT_RULES) | {"away_goals": away_goals}
    found["champions-league", 2020, "final"] = _all(
        RuleEvidence(
            "official",
            _UEFA_2020 + "8hkCRRSUuxcKJ2UdITokAg",
            "Regulations of the UEFA Champions League 2020/21, article 19",
        ),
        *_KNOCKOUT_RULES,
    )
    return found


CHECKED: Final[_Evidence] = (
    _premier_league() | _bundesliga() | _la_liga() | _serie_a() | _ligue_1() | _champions_league()
)
