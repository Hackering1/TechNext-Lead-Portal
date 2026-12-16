"""Deterministic qualification gates. No scraping or inferred private data."""
import re

# Require evidence that an organization wants another company to help, not
# simply that it is recruiting its own employees.
EXTERNAL = re.compile(
    r"\b(?:c2c|corp[- ]to[- ]corp|c2h|contract[- ]to[- ]hire|"
    r"(?:staffing|recruitment|manpower|resourcing|technology|implementation|delivery|outsourcing|software development|ERP|enterprise software|IT service) (?:partners?|vendors?|agenc(?:y|ies)|service providers?)|"
    r"vendor (?:onboarding|empanelment|registration|enlistment|partners?|panels?|requirements?|collaboration|partnerships?)|"
    r"preferred (?:staffing )?vendors?|empanelment of (?:agencies|firms|vendors|service providers)|"
    r"(?:staff|resource|team) augmentation|(?:it|technical|contract|permanent) staffing (?:requirements?|vendors?|services)|"
    r"recruitment process outsourcing|rpo partners?|subcontract(?:or|ors|ing)|"
    r"(?:share|send|submit) (?:your |candidate )?profiles|third[- ]party (?:vendors?|agencies)|"
    r"manpower outsourcing|workforce outsourcing|IT service providers|technology consulting firms|staffing organizations)\b", re.I)
INTENT = re.compile(
    r"\b(?:looking for|seeking|need(?:ed|s)?|require(?:d|ments?|s)?|"
    r"invites?|invitation|open(?:ing|ed)?|onboarding|empanelment|registration|"
    r"request for|partner with|share|send|submit|accept(?:ing|ed)?|hiring|"
    r"urgent|immediate|rfp|rfq|eoi|tender|c2c|c2h|looking to connect|calling all|expanding)\b", re.I)
FORMAL = re.compile(
    r"\b(?:rfp|rfq|eoi|request for (?:proposals?|quotations?|empanelment)|"
    r"tender(?: notice| reference| for)?|invites? (?:eligible |qualified )?(?:firms|vendors|bids|proposals|tenders)|"
    r"selection of (?:an? )?(?:agency|firm|company|service provider)|procurement)\b", re.I)
NO_VENDOR = re.compile(
    r"\b(?:no (?:third[- ]part(?:y|ies)|(?:staffing |recruitment )?(?:vendors?|agencies)|c2c|corp[- ]to[- ]corp)|"
    r"(?:vendors?|agencies|third[- ]parties|c2c) (?:not (?:allowed|accepted|considered)|need not apply)|"
    r"(?:direct|individual) (?:applicants?|candidates?) only|w2 only|no sponsorship or c2c)\b", re.I)
INDIVIDUAL = re.compile(
    r"\b(?:is hiring|are hiring|hiring|recruitment of|invites? applications|applications (?:are )?(?:invited|open)|"
    r"empanel(?:ment of)? (?:candidates|individuals)|apply (?:online|now|by)|"
    r"(?:job|career) (?:vacanc(?:y|ies)|openings?)|job seekers|walk[- ]?in interview)\b", re.I)
# These products/connectivity requests are distinct from software, analytics
# and staffing. An explicit separate TechNext scope overrides this exclusion.
OFF_SCOPE = re.compile(
    r"\b(?:digital data line|leased line|internet connectivity|network connectivity|"
    r"telephone lines?|endpoint detection and response|office furniture|hardware supply)\b", re.I)
SCOPE = re.compile(
    r"\b(?:data (?:engineer(?:ing|s)?|analyst(?:s)?|analytics|science|scientists?|warehouse|warehousing|platform|migration|management)|"
    r"business intelligence|power bi|qlik|tableau|cloud (?:services|migration|hosting|platform|computing)|"
    r"analytics|AI/ML|machine learning|ERP|enterprise resource planning|IT service providers|technology consulting|AI[- ]enabled|AI business insights|IT (?:staffing|manpower|services|consulting|managed services|support|resources?)|"
    r"managed IT services|technical (?:staffing|manpower|recruitment)|"
    r"staff(?:ing)? (?:augmentation|services|partners?|vendors?|requirements?)|"
    r"recruitment (?:vendors?|agenc(?:y|ies)|partner|process outsourcing)|"
    r"resource augmentation|contract staffing|permanent staffing|RPO|BPO services|business process outsourcing|contact cent(?:er|re) (?:services|operations)|"
    r"manpower outsourcing|workforce outsourcing|"
    r"software (?:development|engineering|implementation|maintenance|testing|developer[s]?|engineer[s]?)|"
    r"(?:java|python|javascript|\.net|react|angular|node\.js|full[- ]stack|front[- ]end|back[- ]end|cloud|devops) (?:developers?|engineers?|consultants?|architects?)|"
    r"application (?:development|maintenance|support)|web development|website development|"
    r"UI/UX|full[- ]stack|(?:implementation|development) of .{0,80}(?:portal|software|platform))\b", re.I)
TEST_ONLY = re.compile(r"\b(?:internal QA record|test(?:ing)? portal approval|fake lead|demo lead)\b", re.I)


def hard_rejection(text, *, scope_text=None):
    """Only unambiguous exclusions; usable for existing records or imports."""
    text = text or ""
    if TEST_ONLY.search(text):
        return "Internal test record"
    if NO_VENDOR.search(text):
        return "External staffing vendors are explicitly excluded"
    if INDIVIDUAL.search(text) and not EXTERNAL.search(text):
        # Clearly direct individual recruitment (even if 'empanelment' appears).
        return "Individual recruitment, no evidenced external vendor request"
    # Evaluate scope on the actual requirement/title rather than long boilerplate.
    scope = scope_text or text
    scope = re.split(r"[,;]\s*not\s+", scope, maxsplit=1, flags=re.I)[0]
    if OFF_SCOPE.search(scope) and not SCOPE.search(scope):
        return "Requirement does not match TechNext's services"
    return ""


def evaluate(text, signal_type, *, skills=(), scope_text=None):
    """Return a buyer-evidence decision; general job ads are not qualified leads."""
    text = text or ""
    hard = hard_rejection(text, scope_text=scope_text)
    if hard:
        return False, hard
    external = EXTERNAL.search(text)
    formal = FORMAL.search(text)
    intent = INTENT.search(text)
    # The extracted skills are not enough: require technical/service scope in
    # the original source, not just a model's optimistic classification.
    scope = SCOPE.search(text) or (external and any(
        re.search(r"(?<![a-z])" + re.escape(str(s)) + r"(?![a-z])", text, re.I)
        for s in skills if len(str(s)) >= 3
    ))
    if not scope:
        return False, "No evidenced TechNext service or technology match"
    if signal_type == "project_work" and (formal or (external and intent)):
        return True, "Buyer procurement or project partner request"
    if external and intent:
        return True, "Explicit external staffing/vendor request"
    return False, "No evidenced request for an external supplier; verify separately"
