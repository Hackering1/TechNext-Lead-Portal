"""Qualify public hiring and partner search results without fetching job-board pages."""
import re
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import agent
import domain_discovery

SECTOR = re.compile(
    r"\b(?:(?-i:IT)|technology|software|developer|devops|cybersecurity|cloud|data (?:engineer|analyst|science)"
    r"|BPO|business process outsourcing|customer (?:service|support)|call cent(?:er|re)|contact cent(?:er|re)"
    r"|staffing|recruitment|recruiter|manpower|staff augmentation|RPO|telecom(?:munications)?|fiber|fibre|FTTH"
    r"|network (?:engineer|operations)|logistics?|warehouse|supply chain|freight|fleet|last.mile|dispatch)\b", re.I,
)
PARTNER = re.compile(
    r"\b(?:looking (?:for|to (?:partner|collaborate|connect) with)|seek(?:s|ing)|invites?|"
    r"need(?:s|ed)?|want(?:s|ed)?|onboard(?:s|ing)?|request(?:s|ing)?|empanel(?:s|ling)?|"
    r"partner(?:ing)? with|collaborat(?:e|ing) with)\b[^.!?;\n]{0,85}"
    r"\b(?:staffing|hiring|recruitment|resourcing|outsourcing|delivery|BPO|technology|IT|telecom|logistics?|vendor)"
    r"\s+(?:sub[- ]?)?(?:partners?|agenc(?:y|ies)|firms?|compan(?:y|ies)|suppliers?|vendors?|providers?)\b"
    r"|\b(?:vendor empanelment|vendor onboarding|request for empanelment)\b", re.I,
)
HIRING = re.compile(
    r"\b(?:hiring|recruiting|join our team|job openings?|vacanc(?:y|ies)|looking for (?:an?|experienced)|"
    r"applications? (?:open|invited)|immediate requirement|walk[- ]in|bulk hiring)\b", re.I,
)
CLOSED = re.compile(
    r"\b(?:no longer accepting applications|job (?:has )?expired|position (?:has been )?filled|"
    r"applications? (?:are )?closed|this (?:job|posting|listing) (?:is |has been )?(?:closed|removed|unavailable)"
    r"|no (?:agencies|vendors|recruiters)|strictly no (?:third.party|consultancies))\b", re.I,
)
REPLIES = re.compile(r"\b(?:comments?|replies)\s*[:\n]|\bview all \d+ comments\b", re.I)
CONTACT_CUE = re.compile(
    r"\b(?:e-?mail|contact|call|whatsapp|tel(?:ephone)?|phone|reach out|send|share|apply|forward)\b", re.I,
)
SITE_CONTACT = re.compile(r"\b(?:privacy policy|report this job|help cent(?:er|re)|website support)\b", re.I)
TIMESTAMP_PREFIX = re.compile(r"^\s*(?:\d{1,2}:)?\d{1,2}\s*(?:AM|PM)\b\s*", re.I)
TIMESTAMP_IN_EXCERPT = re.compile(r"(?:^|(?<=[.!?])\s+)(?:\d{1,2}:)?\d{1,2}\s*(?:AM|PM)\b\s*", re.I)
ROLE_SUFFIX = re.compile(r"\s+with\s+\d+\b.*|\s*[|–—]\s*.*|\s+-\s+.*|\s+Job (?:at|for)\s+.*", re.I)
EXPERIENCE = re.compile(r"\b(\d{1,2}(?:\s*(?:[-–]|to)\s*\d{1,2}|\+)?)\s+years?\s+(?:of\s+)?(?:work\s+)?experience\b", re.I)
NUMBER = re.compile(r"(?<![\w/-])(?:\+\d{1,3}[ -]?)?(?:\(\d{2,4}\)[ -]?|\d{2,5}[ -])?\d(?:[ -]?\d){8,11}(?![\w/-])")
EMPLOYER = re.compile(
    r"(?im)\b(?:company|employer|hiring organisation|hiring organization)\s*:\s*([^\n;|]{2,90}?)(?:\.\s+(?=[A-Z])|[\n;|]|$)"
    r"|\b([\w][\w &.'-]{1,75}?)\s+(?:is hiring|is seeking|is recruiting|is looking for)\b",
)
QUERY_SCOPE = '("software engineer" OR BPO OR staffing OR telecom OR logistics OR warehouse)'
QUERIES = (
    ("LinkedIn partner requests", 'site:linkedin.com ("looking for staffing partners" OR "recruitment vendors" '
     'OR "vendor empanelment" OR "outsourcing partners" OR "logistics partners") India',
     'site:linkedin.com/posts "looking for staffing partners"'),
    ("LinkedIn hiring posts", "site:linkedin.com/jobs/view " + QUERY_SCOPE + " India",
     'site:linkedin.com/jobs "customer service" India'),
    ("Naukri vacancies", "site:naukri.com " + QUERY_SCOPE,
     'site:naukri.com "job description" "BPO"'),
    ("Indeed vacancies", "site:in.indeed.com " + QUERY_SCOPE,
     'site:in.indeed.com/viewjob warehouse "job description"'),
    ("foundit vacancies", "site:foundit.in/job " + QUERY_SCOPE,
     'site:foundit.in "Job Description" telecom'),
)


def listing_url(value):
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower().rstrip(".")
        if parts.scheme != "https" or parts.username or parts.password or parts.port not in (443, None):
            return "", ""
    except ValueError:
        return "", ""
    path = parts.path.rstrip("/")
    query = ""
    if (host in ("linkedin.com", "www.linkedin.com", "in.linkedin.com")
            and re.fullmatch(r"/(?:posts/[^/]+|feed/update/urn:li:activity:\d+|jobs/view/[^/]+)", path)):
        board = "LinkedIn"
        host = "www.linkedin.com"
    elif host in ("naukri.com", "www.naukri.com") and re.fullmatch(r"/job-listings-[^/]+", path):
        board = "Naukri"
        host = "www.naukri.com"
    elif host in ("indeed.com", "www.indeed.com", "in.indeed.com") and path in ("/viewjob", "/rc/clk"):
        identifier = parse_qs(parts.query).get("jk", [""])[0]
        if not re.fullmatch(r"[a-fA-F0-9]{8,32}", identifier):
            return "", ""
        board, host, path, query = "Indeed", "in.indeed.com", "/viewjob", urlencode({"jk": identifier})
    elif host in ("foundit.in", "www.foundit.in") and re.fullmatch(r"/job/[^/]+", path):
        board = "foundit"
        host = "www.foundit.in"
    else:
        return "", ""
    return board, urlunsplit(("https", host, path, query, ""))


def _slug(value):
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def naukri_company(title, url):
    # Naukri can put the city before or after the employer in its indexed title.
    # The listing slug puts the named employer directly after the role.
    parts = re.split(r"\s+[-–—]\s+", title)
    role = _slug(parts[0])
    listing = urlsplit(url).path.removeprefix("/job-listings-")
    if not role or not listing.startswith(role + "-"):
        return ""
    remainder = listing[len(role) + 1:]
    listing_without_experience = re.split(r"-\d+-to-\d+-years(?:-|$)", remainder, maxsplit=1)[0]
    for location in parts[1:]:
        suffix = "-" + _slug(location)
        if not listing_without_experience.endswith(suffix):
            continue
        without_location = listing_without_experience[:-len(suffix)]
        matches = [part.strip() for part in parts[1:] if part != location and _slug(part)
                   and (without_location == _slug(part) or without_location.endswith("-" + _slug(part)))]
        if matches:
            return max(matches, key=len)
    candidates = [part.strip() for part in parts[1:] if _slug(part) and remainder.startswith(_slug(part) + "-")]
    return max(candidates, key=len, default="")


def _company(title, text, board, job, url):
    employer = naukri_company(title, url) if board == "Naukri" else ""
    match = EMPLOYER.search(text)
    if employer:
        name = employer
    elif match and (board != "Naukri" or match[1]):
        name = (match[1] or match[2]).strip()
    elif job and (match := re.search(r"\bJob (?:for .{2,100} )?at (.{2,85}?)(?: in |,|\s*\||$)", title, re.I)):
        name = match[1].strip()
    elif job and (match := re.match(r"(.{2,85}?) hiring .{3,}", title, re.I)):
        name = match[1].strip()
    elif board == "Indeed" and (match := re.search(
            r"(?:^|[.…]\s+)([A-Z][\w&' -]{2,70}\s(?:Ltd\.?|LLP|Inc\.?|Limited|Pvt\.?\s+Ltd\.?))"
            r"\s*(?:[.…]|\n|Apply|$)", text)):
        name = match[1].strip()
    elif board == "LinkedIn" and (match := re.search(
            r"\b[Aa]t ([A-Z][\w .&'-]{2,75}),\s+we\b", text)):
        name = match[1].strip()
    else:
        return ""
    name = TIMESTAMP_IN_EXCERPT.split(name)[-1].strip()
    if re.match(r"(?i)^(?:we|our team|the company|client|confidential|naukri|linkedin|indeed|foundit)\b", name):
        return ""
    return name


def role_title(title):
    return ROLE_SUFFIX.sub("", title).strip()


def listing_details(title, text):
    result = {}
    if match := EXPERIENCE.search(title):
        result["experience"] = f"{match[1]} years"
    for key, pattern in (
        ("work_mode", r"\b(?:work mode|work arrangement|work location)\s*:\s*(remote|hybrid|on.?site|in person|work from home)\b"),
        ("employment_type", r"\b(?:employment type|job type)\s*:\s*(full.time|part.time|contract|temporary|permanent|internship)\b"),
    ):
        if match := re.search(pattern, text, re.I):
            result[key] = match[1]
    return result


def qualify(result):
    board, url = listing_url(result.get("url", ""))
    title = " ".join((result.get("title") or "").split())[:260]
    snippet = REPLIES.split(result.get("snippet") or "", maxsplit=1)[0].strip()[:2200]
    supplemental = "\n".join((result.get("extra_snippets") or [])[:3])[:2200] if board != "LinkedIn" else ""
    text = "\n".join(filter(None, (title, snippet, supplemental)))
    if not board or not title or not SECTOR.search(text) or CLOSED.search(text):
        return None
    partner = PARTNER.search(snippet) or PARTNER.search(title)
    if (agent.is_supplier_catalog(text) and not partner) or agent.deadline_passed(agent.notice_deadline(text)):
        return None
    job = board != "LinkedIn" or urlsplit(url).path.startswith("/jobs/view/")
    hiring = HIRING.search(snippet) or HIRING.search(title)
    if not (partner or job or hiring):
        return None
    company = _company(title, text, board, job, url)
    if not company and not partner:
        return None
    if partner or not job:
        evidence = snippet if (partner or hiring).string == snippet else title
        start = (partner or hiring).start()
        requirement = " ".join(evidence[start:start + 290].split()).rstrip(" .…")
    else:
        requirement = role_title(title)
    contact_text = "\n".join(filter(None, (snippet, supplemental)))
    contact = agent.notice_contact(contact_text, designated_only=True)
    if board == "LinkedIn" and "name" not in contact and re.search(r"\b(?:DM|message|contact) me\b", snippet, re.I):
        author = re.search(r"\|\s*([A-Z][\w.'’-]+(?:\s+[A-Z][\w.'’-]+){1,4})\s*(?=\||$)", title)
        if author and author[1] not in ("LinkedIn Jobs", "LinkedIn India"):
            contact["name"] = author[1]
    # Read channels only from a recruiting instruction in the published excerpt.
    for line in re.split(r"[\n;•]|(?<=[.!?])\s+", contact_text):
        if not CONTACT_CUE.search(line) or SITE_CONTACT.search(line):
            continue
        if "email" not in contact and (email := agent.EMAIL_RE.search(line)):
            if email[0].split("@")[0].lower() not in ("noreply", "no-reply"):
                contact["email"] = email[0]
        if "phone" not in contact and re.search(r"\b(?:call|whatsapp|phone|tel(?:ephone)?)\b", line, re.I):
            if phone := NUMBER.search(line):
                contact["phone"] = phone[0]
    analysis = agent.rules_extract(text, url)
    website = re.search(r"\b(?:company|employer) website\s*:\s*(https?://[^\s,;]+)", contact_text, re.I)
    analysis.update(
        company=company, domain=domain_discovery._host(website[1].rstrip(".!")) if website else "",
        requirement=requirement, relevant=True, supplier_page=False,
        signal_type="staffing_partnership" if partner else "staffing_requirement", analysis_mode="rules",
        closed_notice=False, notice_contact=contact,
        contact_name=contact.get("name", ""), contact_title=contact.get("title", ""), contact_email=contact.get("email", ""),
    )
    return board, url, text, analysis
