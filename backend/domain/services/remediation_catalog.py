"""Vetted remediation for well-known analyzer rules, written in advance and never model-generated.

Only rules whose fix is standard and does not depend on the surrounding code's intent
are listed. Type errors (mypy, tsc) and parser-specific cases whose safe fix varies
(lxml: B320/B410) are deliberately left to the reviewed model path.
"""

_XML_PARSE = ("Parse untrusted XML with the defusedxml equivalent of this parser (defusedxml.ElementTree, "
              ".minidom, .pulldom, .sax or .expatreader), or call defusedxml.defuse_stdlib() first. "
              "Add defusedxml as a dependency.")
_XML_IMPORT = ("Import the parser from defusedxml instead (for example import defusedxml.ElementTree as ET) "
               "so untrusted XML cannot trigger entity-expansion or external-entity attacks.")
_SECRET = ("Load this secret from an environment variable or a secret manager instead of the source code, "
           "and rotate it if the value was ever real.")
_UNUSED = "Remove the unused name, or use it where it was intended."

CATALOG = {
    **{f"BANDIT-B{number}": _XML_PARSE for number in range(313, 320)},  # xml.etree, sax, expat, minidom, pulldom
    **{f"BANDIT-B{number}": _XML_IMPORT for number in range(405, 410)},
    "BANDIT-B310": ("Validate the URL before opening it: allow only the schemes you expect (for example check "
                    "urllib.parse.urlsplit(url).scheme in {'https'}) so file:// or custom schemes cannot be opened."),
    "BANDIT-B105": _SECRET, "BANDIT-B106": _SECRET, "BANDIT-B107": _SECRET,
    "BANDIT-B602": ("Pass the command as an argument list with shell=False (the default) and never build a shell "
                    "string from untrusted input."),
    "BANDIT-B608": "Use a parameterised query with bound values instead of building SQL with string formatting.",
    "BANDIT-B506": "Use yaml.safe_load (or yaml.load with Loader=yaml.SafeLoader) for YAML that is not fully trusted.",
    "BANDIT-B324": ("Use hashlib.sha256 or stronger. If MD5 or SHA-1 is needed for a non-security purpose, pass "
                    "usedforsecurity=False."),
    "BANDIT-B101": ("If this is not test code, replace the assert with an explicit check that raises an exception: "
                    "assert statements are removed when Python runs with -O."),
    "RUFF-F401": "Remove the unused import, or list it in __all__ if it is intentionally re-exported.",
    "RUFF-F841": "Remove the unused local variable, or use it if the assignment was meant to be read.",
    "ESLINT-no-unused-vars": _UNUSED,
}


def vetted_remediation(rule_id):
    return CATALOG.get(str(rule_id or ""))
