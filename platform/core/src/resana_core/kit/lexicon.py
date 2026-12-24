"""Skills, roles, cities and industries in Persian and English, with their aliases.

Shared vocabulary for ``/platform/v1/skills/normalize``, ``/match/score`` and network search, so
every product names a skill the same way. Ported from Ahanroba's lexicon.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from typing import Any

ZWNJ = "\u200c"
_CHAR_MAP = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ك": "ک",
        "ة": "ه",
        "ۀ": "ه",
        "أ": "ا",
        "إ": "ا",
        "ٱ": "ا",
        "\u200d": "",
        "\u200e": "",
        "\u200f": "",
        "ـ": "",
        "\xa0": " ",
        **{chr(1776 + i): str(i) for i in range(10)},
        **{chr(1632 + i): str(i) for i in range(10)},
    }
)
_DIACRITICS = re.compile("[ً-ٰٟۖ-ۭ]")
_SPACES = re.compile("[ \\t\\r\\f\\v]+")
_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_TOKEN_SPLIT = re.compile("[\\s\u200c,،;؛:/|()\\[\\]{}«»\\\"'!?؟.]+")


def normalize_fa(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_CHAR_MAP)
    text = _DIACRITICS.sub("", text)
    text = re.sub(f"{ZWNJ}+", ZWNJ, text)
    text = re.sub(f" ?{ZWNJ} ?", ZWNJ, text)
    return _SPACES.sub(" ", text).strip()


def fold(text: str) -> str:
    return normalize_fa(text).replace(ZWNJ, "").casefold()


def tokens(text: str) -> list[str]:
    folded = normalize_fa(text).casefold()
    return [t for t in _TOKEN_SPLIT.split(folded) if t]


def to_latin_digits(value: str) -> str:
    return value.translate(_CHAR_MAP)


class Kind(StrEnum):
    SKILL = "skill"
    ROLE = "role"
    SENIORITY = "seniority"
    CITY = "city"
    INDUSTRY = "industry"
    REMOTE = "remote"


@dataclass(frozen=True, slots=True)
class Concept:
    kind: Kind
    key: str
    fa: str
    en: str
    aliases: tuple[str, ...]


def _c(kind: Kind, key: str, fa: str, en: str, *aliases: str) -> Concept:
    return Concept(kind, key, fa, en, (key, fa, en, *aliases))


S, R, L, C, IND = (Kind.SKILL, Kind.ROLE, Kind.SENIORITY, Kind.CITY, Kind.INDUSTRY)
CONCEPTS: tuple[Concept, ...] = (
    _c(S, "go", "Go", "Go", "golang", "گولنگ", "گو", "go lang", "گو لنگ"),
    _c(S, "python", "پایتون", "Python", "paython", "py", "پیتون"),
    _c(S, "java", "جاوا", "Java", "j2ee", "jvm"),
    _c(S, "kotlin", "کاتلین", "Kotlin", "کوتلین"),
    _c(S, "javascript", "جاوااسکریپت", "JavaScript", "js", "جاوا اسکریپت", "ecmascript"),
    _c(S, "typescript", "تایپ\u200cاسکریپت", "TypeScript", "ts", "تایپ اسکریپت"),
    _c(S, "react", "ری\u200cاکت", "React", "reactjs", "react.js", "ریاکت", "ری اکت"),
    _c(S, "nextjs", "نکست", "Next.js", "next.js", "next js"),
    _c(S, "vue", "ویو", "Vue", "vuejs", "vue.js"),
    _c(S, "angular", "انگولار", "Angular"),
    _c(S, "nodejs", "نود", "Node.js", "node", "nodejs", "node js", "نود جی اس"),
    _c(S, "php", "پی\u200cاچ\u200cپی", "PHP", "پی اچ پی"),
    _c(S, "laravel", "لاراول", "Laravel"),
    _c(S, "django", "جنگو", "Django", "دجنگو"),
    _c(S, "fastapi", "فست\u200cای\u200cپی\u200cآی", "FastAPI", "fast api"),
    _c(S, "csharp", "سی\u200cشارپ", "C#", "c sharp", "سی شارپ", "csharp"),
    _c(S, "dotnet", "دات\u200cنت", "\u200e.NET", ".net", "dotnet", "دات نت", "asp.net"),
    _c(S, "rust", "راست", "Rust"),
    _c(S, "cpp", "سی\u200cپلاس\u200cپلاس", "C++", "c++", "سی پلاس پلاس"),
    _c(S, "flutter", "فلاتر", "Flutter", "dart"),
    _c(S, "android", "اندروید", "Android"),
    _c(S, "ios", "آی\u200cاواس", "iOS", "swift", "سوئیفت", "آی او اس"),
    _c(S, "kubernetes", "کوبرنتیز", "Kubernetes", "k8s", "کوبرنتیس", "کوبر"),
    _c(S, "docker", "داکر", "Docker", "container", "کانتینر"),
    _c(S, "linux", "لینوکس", "Linux"),
    _c(S, "terraform", "ترافرم", "Terraform", "opentofu"),
    _c(S, "aws", "ای\u200cدبلیواس", "AWS", "amazon web services"),
    _c(S, "postgresql", "پستگرس", "PostgreSQL", "postgres", "pg", "پستگرس کیوال"),
    _c(S, "mysql", "مای\u200cاس\u200cکیوال", "MySQL", "mariadb"),
    _c(S, "sql", "اس\u200cکیوال", "SQL", "اس کیو ال"),
    _c(S, "redis", "ردیس", "Redis", "valkey"),
    _c(S, "kafka", "کافکا", "Kafka"),
    _c(S, "elasticsearch", "الستیک", "Elasticsearch", "elastic", "opensearch"),
    _c(
        S,
        "microservices",
        "میکروسرویس",
        "Microservices",
        "microservice",
        "میکروسرویس\u200cها",
        "مایکروسرویس",
    ),
    _c(S, "grpc", "جی\u200cآرپی\u200cسی", "gRPC"),
    _c(
        S,
        "machine_learning",
        "یادگیری ماشین",
        "Machine learning",
        "ml",
        "machine learning",
        "ماشین لرنینگ",
    ),
    _c(S, "deep_learning", "یادگیری عمیق", "Deep learning", "deep learning", "dl"),
    _c(
        S,
        "data_analysis",
        "تحلیل داده",
        "Data analysis",
        "data analysis",
        "دیتا آنالیز",
        "analytics",
    ),
    _c(S, "pandas", "پانداس", "pandas"),
    _c(S, "figma", "فیگما", "Figma"),
    _c(S, "ui_design", "طراحی رابط کاربری", "UI design", "ui", "ui/ux", "رابط کاربری"),
    _c(S, "ux", "تجربه کاربری", "UX", "user experience", "یو ایکس"),
    _c(S, "accounting", "حسابداری", "Accounting", "hesabdari"),
    _c(S, "excel", "اکسل", "Excel", "ms excel"),
    _c(S, "sales", "فروش", "Sales", "forush"),
    _c(
        S,
        "digital_marketing",
        "دیجیتال مارکتینگ",
        "Digital marketing",
        "marketing",
        "بازاریابی",
        "مارکتینگ",
    ),
    _c(S, "seo", "سئو", "SEO"),
    _c(S, "recruiting", "جذب نیرو", "Recruiting", "recruitment", "استخدام"),
    _c(S, "network", "شبکه", "Networking", "ccna", "network"),
    _c(S, "security", "امنیت", "Security", "infosec", "cybersecurity", "امنیت سایبری"),
    _c(S, "testing", "تست نرم\u200cافزار", "Software testing", "qa", "test automation", "selenium"),
    _c(S, "payments", "پرداخت", "Payments", "payment", "psp", "پرداخت\u200cیاری", "درگاه پرداخت"),
    _c(
        R,
        "software_engineer",
        "برنامه\u200cنویس",
        "Software engineer",
        "developer",
        "programmer",
        "engineer",
        "برنامه نویس",
        "توسعه\u200cدهنده",
        "توسعه دهنده",
        "مهندس نرم\u200cافزار",
        "مهندس نرم افزار",
        "barnamenevis",
        "software developer",
        "dev",
    ),
    _c(
        R,
        "backend_engineer",
        "برنامه\u200cنویس بک\u200cاند",
        "Backend engineer",
        "backend",
        "back-end",
        "back end",
        "بک\u200cاند",
        "بکند",
        "بک اند",
        "backend developer",
        "backend engineer",
        "server side",
    ),
    _c(
        R,
        "frontend_engineer",
        "برنامه\u200cنویس فرانت\u200cاند",
        "Frontend engineer",
        "frontend",
        "front-end",
        "front end",
        "فرانت\u200cاند",
        "فرانت",
        "فرانت اند",
        "frontend developer",
    ),
    _c(
        R,
        "fullstack_engineer",
        "برنامه\u200cنویس فول\u200cاستک",
        "Full-stack engineer",
        "fullstack",
        "full-stack",
        "full stack",
        "فول\u200cاستک",
        "فول استک",
    ),
    _c(
        R,
        "mobile_engineer",
        "برنامه\u200cنویس موبایل",
        "Mobile engineer",
        "mobile developer",
        "موبایل",
    ),
    _c(
        R,
        "devops_engineer",
        "مهندس دواپس",
        "DevOps engineer",
        "devops",
        "دواپس",
        "sre",
        "site reliability",
        "دِواپس",
        "dev ops",
    ),
    _c(
        R,
        "data_scientist",
        "دانشمند داده",
        "Data scientist",
        "data science",
        "دیتا ساینس",
        "دیتا ساینتیست",
    ),
    _c(R, "data_engineer", "مهندس داده", "Data engineer", "دیتا انجینیر"),
    _c(R, "ml_engineer", "مهندس یادگیری ماشین", "ML engineer", "ml engineer", "ai engineer"),
    _c(R, "qa_engineer", "کارشناس تست", "QA engineer", "tester", "qa engineer", "تستر"),
    _c(
        R,
        "product_manager",
        "مدیر محصول",
        "Product manager",
        "pm",
        "product owner",
        "پروداکت منیجر",
    ),
    _c(
        R,
        "product_designer",
        "طراح محصول",
        "Product designer",
        "designer",
        "طراح",
        "ui designer",
        "ux designer",
        "طراح رابط کاربری",
    ),
    _c(R, "project_manager", "مدیر پروژه", "Project manager", "scrum master"),
    _c(R, "accountant", "حسابدار", "Accountant", "hesabdar"),
    _c(
        R,
        "sales_representative",
        "کارشناس فروش",
        "Sales representative",
        "sales expert",
        "salesperson",
    ),
    _c(R, "marketing_specialist", "کارشناس بازاریابی", "Marketing specialist", "marketer"),
    _c(
        R,
        "hr_specialist",
        "کارشناس منابع انسانی",
        "HR specialist",
        "hr",
        "منابع انسانی",
        "human resources",
    ),
    _c(R, "support_specialist", "کارشناس پشتیبانی", "Support specialist", "support", "پشتیبانی"),
    _c(L, "junior", "جونیور", "Junior", "jr", "تازه\u200cکار", "کم تجربه", "entry level"),
    _c(L, "mid", "میان\u200cرده", "Mid-level", "mid level", "mid-level", "میانی", "intermediate"),
    _c(L, "senior", "ارشد", "Senior", "sr", "سنیور", "arshad", "باتجربه", "experienced"),
    _c(
        L,
        "lead",
        "لید",
        "Lead",
        "team lead",
        "tech lead",
        "سرپرست",
        "سرپرست تیم",
        "principal",
        "staff",
    ),
    _c(C, "tehran", "تهران", "Tehran", "تهرون", "tehroon"),
    _c(C, "isfahan", "اصفهان", "Isfahan", "esfahan"),
    _c(C, "shiraz", "شیراز", "Shiraz"),
    _c(C, "mashhad", "مشهد", "Mashhad"),
    _c(C, "tabriz", "تبریز", "Tabriz"),
    _c(C, "karaj", "کرج", "Karaj"),
    _c(C, "qom", "قم", "Qom"),
    _c(C, "ahvaz", "اهواز", "Ahvaz"),
    _c(C, "rasht", "رشت", "Rasht"),
    _c(C, "kerman", "کرمان", "Kerman"),
    _c(C, "yazd", "یزد", "Yazd"),
    _c(C, "kish", "کیش", "Kish"),
    _c(
        IND,
        "fintech",
        "فین\u200cتک",
        "Fintech",
        "فینتک",
        "فین تک",
        "fin-tech",
        "financial technology",
        "پرداخت الکترونیک",
    ),
    _c(IND, "banking", "بانکی", "Banking", "بانک", "bank"),
    _c(
        IND,
        "ecommerce",
        "تجارت الکترونیک",
        "E-commerce",
        "e-commerce",
        "ecommerce",
        "ای\u200cکامرس",
        "فروشگاه اینترنتی",
        "ای کامرس",
    ),
    _c(IND, "healthtech", "سلامت دیجیتال", "Healthtech", "health tech", "پزشکی", "سلامت"),
    _c(IND, "edtech", "آموزش آنلاین", "Edtech", "ed tech", "آموزش"),
    _c(IND, "gaming", "بازی\u200cسازی", "Gaming", "game", "games", "بازی", "گیم"),
    _c(IND, "telecom", "مخابرات", "Telecom", "telecommunications", "اپراتور"),
    _c(IND, "logistics", "لجستیک", "Logistics", "حمل و نقل", "transport"),
    _c(IND, "insurance", "بیمه", "Insurance", "insurtech"),
    _c(IND, "saas", "نرم\u200cافزار سازمانی", "SaaS", "b2b software"),
    _c(IND, "media", "رسانه", "Media", "content"),
    _c(IND, "retail", "خرده\u200cفروشی", "Retail", "chain store", "فروشگاه زنجیره\u200cای"),
    _c(IND, "manufacturing", "تولیدی", "Manufacturing", "کارخانه", "industrial"),
    _c(
        Kind.REMOTE,
        "remote",
        "دورکار",
        "Remote",
        "دورکاری",
        "ریموت",
        "از راه دور",
        "dorkar",
        "remote work",
        "wfh",
        "work from home",
        "dourkar",
    ),
)
BACKEND_SKILLS = frozenset(
    {
        "go",
        "python",
        "java",
        "kotlin",
        "php",
        "laravel",
        "django",
        "fastapi",
        "nodejs",
        "csharp",
        "dotnet",
        "rust",
        "cpp",
    }
)
_MAX_NGRAM = 4


@cache
def _index() -> dict[tuple[str, ...], Concept]:
    idx: dict[tuple[str, ...], Concept] = {}
    for concept in CONCEPTS:
        for alias in concept.aliases:
            toks = tuple(tokens(alias))
            if not toks:
                continue
            idx.setdefault(toks, concept)
            if len(toks) > 1:
                idx.setdefault(("".join(toks),), concept)
    return idx


@dataclass(frozen=True, slots=True)
class Match:
    concept: Concept
    start: int
    end: int


def match_concepts(text: str) -> tuple[list[Match], list[str]]:
    toks = tokens(text)
    idx = _index()
    matches: list[Match] = []
    i = 0
    while i < len(toks):
        hit: Match | None = None
        for n in range(min(_MAX_NGRAM, len(toks) - i), 0, -1):
            window = tuple(toks[i : i + n])
            concept = idx.get(window) or (idx.get(("".join(window),)) if n > 1 else None)
            if concept is not None:
                hit = Match(concept, i, i + n)
                break
        if hit:
            matches.append(hit)
            i = hit.end
        else:
            i += 1
    return (matches, toks)


def concepts_of(text: str, kind: Kind | None = None) -> list[Concept]:
    found = [m.concept for m in match_concepts(text)[0]]
    return [c for c in found if kind is None or c.kind == kind]


@cache
def by_key(kind: Kind, key: str) -> Concept | None:
    return next((c for c in CONCEPTS if c.kind == kind and c.key == key), None)


def canonical_skill(raw: str) -> str:
    skills = concepts_of(raw, Kind.SKILL)
    if len(skills) == 1 and len(tokens(raw)) <= 3:
        return skills[0].key
    return fold(raw)


def canonical_city(raw: str) -> str | None:
    cities = concepts_of(raw, Kind.CITY)
    return cities[0].key if cities else None


def label(kind: Kind, key: str, locale: str = "en") -> str:
    concept = by_key(kind, key)
    if concept is None:
        return key
    return concept.fa if locale == "fa" else concept.en


FILTER_KINDS: dict[str, Kind] = {
    "roles": Kind.ROLE,
    "skills": Kind.SKILL,
    "locations": Kind.CITY,
    "industries": Kind.INDUSTRY,
    "seniority": Kind.SENIORITY,
}


def filter_labels(filters: dict[str, Any], locale: str = "en") -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for name, kind in FILTER_KINDS.items():
        value = filters.get(name)
        values = value if isinstance(value, list) else [value] if isinstance(value, str) else []
        named = {str(v): label(kind, str(v), locale) for v in values if v}
        if named:
            out[name] = named
    return out


def semantic_tokens(text: str) -> list[str]:
    matches, toks = match_concepts(text)
    out: list[str] = []
    cursor = 0
    for m in matches:
        out.extend(toks[cursor : m.start])
        out.append(f"{m.concept.kind}:{m.concept.key}")
        cursor = m.end
    out.extend(toks[cursor:])
    return out


def expand_terms(keys: Iterable[tuple[Kind, str]]) -> list[str]:
    out: list[str] = []
    for kind, key in keys:
        concept = by_key(kind, key)
        if concept:
            out.extend(fold(a) for a in concept.aliases)
    return out


_NUMBER_WORDS = {
    "یک": 1,
    "دو": 2,
    "سه": 3,
    "چهار": 4,
    "پنج": 5,
    "شش": 6,
    "هفت": 7,
    "هشت": 8,
    "نه": 9,
    "ده": 10,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "panj": 5,
    "se": 3,
    "char": 4,
    "shesh": 6,
    "haft": 7,
    "hasht": 8,
    "dah": 10,
}
# A count starts at the first digit or letter of its word and a word is at most 20 letters,
# so a long run of digits or letters is scanned once instead of once per character.
_YEARS_RE = re.compile(
    r"((?<!\d)\d++|(?<![a-z؀-ۿ])[a-z؀-ۿ]{1,20})\s*\+?\s*(?:سال|year|years|yr|yrs|sal|saal)\b"
)


def years_in(text: str) -> int | None:
    folded = to_latin_digits(fold(text))
    for m in _YEARS_RE.finditer(folded):
        raw = m.group(1)
        if raw.isdigit():
            value = int(raw)
        elif raw in _NUMBER_WORDS:
            value = _NUMBER_WORDS[raw]
        else:
            continue
        if 0 < value <= 40:
            return value
    return None
