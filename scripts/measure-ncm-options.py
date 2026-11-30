#!/usr/bin/env python3
"""Counts how many official CBS/IBS cClassTrib the official calculator accepts for each NCM.

Usage: scripts/measure-ncm-options.py [date]   (date defaults to 2027-03-10)
Needs the official calculator 1.6.1 at CALCULATOR_BASE_URL; takes about 3.5 minutes.
Each check asks the calculator's ncm-aplicavel endpoint, the rule behind REG-011,
so no rule of the Receita is rewritten here.
"""
import collections, datetime, http.client, json, os, sys, urllib.parse

BASE = urllib.parse.urlsplit(os.environ.get("CALCULATOR_BASE_URL", "http://localhost:8080/api/calculadora"))
DATE = sys.argv[1] if len(sys.argv) > 1 else "2027-03-10"
ANY_NCM, TIED, NOT_FOUND = "accept any NCM", "tied to NCMs", "not found"


def fail(message):
    sys.exit(f"measure-ncm-options: {message}")


if BASE.scheme != "http":
    fail(f"CALCULATOR_BASE_URL must be http, the local calculator: {BASE.geturl()}")
try:
    datetime.date.fromisoformat(DATE)
except ValueError:
    fail(f"invalid date {DATE}, expected YYYY-MM-DD")
conn = http.client.HTTPConnection(BASE.hostname, BASE.port or 80, timeout=30)


# Any other status, or an answer that is not JSON, stops the run: a failed call must never count as measured.
def get(path, expected=(200,)):
    try:
        conn.request("GET", f"{BASE.path}/dados-abertos/{path}")
        response = conn.getresponse()
        status, body = response.status, json.loads(response.read())
    except (OSError, http.client.HTTPException, ValueError) as e:
        fail(f"calculator at {BASE.geturl()} failed on {path}: {e!r}")
    if status not in expected:
        fail(f"calculator answered {status} on {path}")
    return status, body


def accepts(code, ncm):
    status, body = get(f"classificacoes-tributarias/ncm-aplicavel?cClassTrib={code}&ncm={ncm}"
                       f"&dataOcorrenciaFatoGerador={DATE}", expected=(200, 404))
    return body["valido"] if status == 200 else None


version = get("versao")[1].get("versaoApp")
if version != "1.6.1":
    fail(f"calculator {version} answered, 1.6.1 expected")
pair = accepts("200035", "10063021"), accepts("000001", "10063021")
if None in pair:
    fail(f"the calculator does not find 200035 or 000001 on {DATE}")
if pair != (False, True):
    fail("ncm-aplicavel does not tell a linked NCM from an unlinked one (REG-011 pair of the fixtures)")

listed = [c["codigo"] for s in get(f"situacoes-tributarias/cbs-ibs?data={DATE}")[1]
          for c in s["classificacoesTributarias"]]
kinds = {True: ANY_NCM, False: TIED, None: NOT_FOUND}
by_kind = collections.defaultdict(list)
for code in listed:
    by_kind[kinds[accepts(code, "00000000")]].append(code)
ncms = [n["ncm"] for n in get(f"ncm/vigentes?data={DATE}")[1] if len(n["ncm"]) == 8]
if not listed or not ncms:
    fail(f"the calculator has no cClassTrib or no NCM in force on {DATE}")
tied_per_ncm = collections.Counter(sum(accepts(code, ncm) is True for code in by_kind[TIED]) for ncm in ncms)

print(f"{DATE}, calculator {version}: {len(listed)} cClassTrib listed for CBS/IBS")
for kind in (ANY_NCM, TIED, NOT_FOUND):
    codes = by_kind[kind]
    print(f"  {len(codes)} {kind}" + (f": {', '.join(codes)}" if kind != ANY_NCM else ""))
print(f"{len(ncms)} NCMs of 8 digits in force, by how many tied cClassTrib accept them:")
for tied, count in sorted(tied_per_ncm.items()):
    print(f"  {tied}: {count} NCMs ({count / len(ncms):.1%})")
print(f"valid cClassTrib per NCM: {len(by_kind[ANY_NCM]) + min(tied_per_ncm)} to "
      f"{len(by_kind[ANY_NCM]) + max(tied_per_ncm)}")
