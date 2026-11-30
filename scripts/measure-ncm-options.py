#!/usr/bin/env python3
"""Counts how many official CBS/IBS cClassTrib the official calculator accepts for each NCM.

Usage: scripts/measure-ncm-options.py [date]   (date defaults to 2027-03-10)
Needs the official calculator 1.6.1 at CALCULATOR_BASE_URL; takes about 3.5 minutes.
Each check asks the calculator's ncm-aplicavel endpoint, the rule behind REG-011,
so no rule of the Receita is rewritten here.
"""
import collections, http.client, json, os, sys, urllib.parse

BASE = urllib.parse.urlsplit(os.environ.get("CALCULATOR_BASE_URL", "http://localhost:8080/api/calculadora"))
DATE = sys.argv[1] if len(sys.argv) > 1 else "2027-03-10"
ANY_NCM, TIED, NOT_FOUND = "accept any NCM", "tied to NCMs", "not found"
conn = http.client.HTTPConnection(BASE.hostname, BASE.port or 80, timeout=30)


def fail(message):
    sys.exit(f"measure-ncm-options: {message}")


def get(path):
    conn.request("GET", f"{BASE.path}/dados-abertos/{path}")
    response = conn.getresponse()
    return response.status, json.loads(response.read())


def accepts(code, ncm):
    status, body = get(f"classificacoes-tributarias/ncm-aplicavel?cClassTrib={code}&ncm={ncm}"
                       f"&dataOcorrenciaFatoGerador={DATE}")
    return body["valido"] if status == 200 else None


try:
    version = get("versao")[1].get("versaoApp")
except OSError as e:
    fail(f"calculator not reachable at {BASE.geturl()}: {e}")
if version != "1.6.1":
    fail(f"calculator {version} answered, 1.6.1 expected")
if accepts("200035", "10063021") is not False or accepts("000001", "10063021") is not True:
    fail("ncm-aplicavel does not tell a linked NCM from an unlinked one (REG-011 pair of the fixtures)")

listed = [c["codigo"] for s in get(f"situacoes-tributarias/cbs-ibs?data={DATE}")[1]
          for c in s["classificacoesTributarias"]]
kinds = {True: ANY_NCM, False: TIED, None: NOT_FOUND}
by_kind = collections.defaultdict(list)
for code in listed:
    by_kind[kinds[accepts(code, "00000000")]].append(code)
ncms = [n["ncm"] for n in get(f"ncm/vigentes?data={DATE}")[1] if len(n["ncm"]) == 8]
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
