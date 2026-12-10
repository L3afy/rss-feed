#!/usr/bin/env python3
"""
SEC Form D mirror for the RSSFEEDRAISINGFI Apps Script.

SEC EDGAR blocks requests from Google Apps Script (Apps Script appends its own
"Google-Apps-Script" tag to the User-Agent, which SEC treats as an undeclared
automated tool). This script runs in GitHub Actions instead, reads the latest
Form D filings, pulls each filing's primary_doc.xml, and writes the raw fields
to formd.json. The Apps Script reads formd.json from raw.githubusercontent.com
and applies its own filters (funds, real estate, debt-only, size threshold...).

Standard library only. Requires the SEC_USER_AGENT environment variable,
e.g. "RaisingFi contact@yourdomain.com" (SEC wants a name + contact email).
"""

import json
import os
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

FEED_URL = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&CIK=&type=D"
            "&company=&dateb=&owner=include&start=0&count=100&output=atom")
OUT_FILE = os.environ.get("FORMD_OUT", "formd.json")
KEEP_DAYS = 7          # filings older than this are dropped from formd.json
REQUEST_GAP = 0.2      # seconds between SEC requests (SEC fair-access limit is 10/s)
ATOM = "{http://www.w3.org/2005/Atom}"


def fetch(url, user_agent):
    req = urllib.request.Request(url, headers={
        "User-Agent": user_agent,
        "Accept-Encoding": "identity",
        "Accept": "application/atom+xml, application/xml, text/xml, */*",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def text(node, path):
    """Text at a slash-separated child path, ignoring XML namespaces."""
    for part in path.split("/"):
        if node is None:
            return ""
        node = next((c for c in node if c.tag.split("}")[-1] == part), None)
    return (node.text or "").strip() if node is not None else ""


def parse_primary_doc(xml_bytes):
    root = ET.fromstring(xml_bytes)
    offering = next((c for c in root if c.tag.split("}")[-1] == "offeringData"), None)
    issuer = next((c for c in root if c.tag.split("}")[-1] == "primaryIssuer"), None)
    sec_types = "typesOfSecuritiesOffered/"
    return {
        "submissionType": text(root, "submissionType"),
        "entityName": text(issuer, "entityName"),
        "city": text(issuer, "issuerAddress/city"),
        "stateOrCountryDescription": text(issuer, "issuerAddress/stateOrCountryDescription"),
        "industryGroupType": text(offering, "industryGroup/industryGroupType"),
        "isPooledInvestmentFundType": text(offering, sec_types + "isPooledInvestmentFundType").lower() == "true",
        "isEquityType": text(offering, sec_types + "isEquityType").lower() == "true",
        "isDebtType": text(offering, sec_types + "isDebtType").lower() == "true",
        "isOptionToAcquireType": text(offering, sec_types + "isOptionToAcquireType").lower() == "true",
        "isSecurityToBeAcquiredType": text(offering, sec_types + "isSecurityToBeAcquiredType").lower() == "true",
        "isBusinessCombinationTransaction":
            text(offering, "businessCombinationTransaction/isBusinessCombinationTransaction").lower() == "true",
        "totalOfferingAmount": text(offering, "offeringSalesAmounts/totalOfferingAmount"),
        "totalAmountSold": text(offering, "offeringSalesAmounts/totalAmountSold"),
        "revenueRange": text(offering, "issuerSize/revenueRange"),
        "signatureDate": text(offering, "signatureBlock/signature/signatureDate"),
        "hasOfferingData": offering is not None and issuer is not None,
    }


def main():
    user_agent = os.environ.get("SEC_USER_AGENT", "").strip()
    if "@" not in user_agent or " " not in user_agent:
        sys.exit("SEC_USER_AGENT must be set to a name plus contact email, e.g. 'RaisingFi contact@yourdomain.com'")

    existing = {"filings": []}
    if os.path.exists(OUT_FILE):
        with open(OUT_FILE, encoding="utf-8") as f:
            existing = json.load(f)
    by_url = {rec["url"]: rec for rec in existing.get("filings", [])}

    feed = ET.fromstring(fetch(FEED_URL, user_agent))
    entries = feed.findall(ATOM + "entry")
    print(f"Feed returned {len(entries)} entries")

    added = 0
    for entry in entries:
        category = entry.find(ATOM + "category")
        if category is None or category.get("term", "").strip().upper() != "D":
            continue  # skip D/A amendments
        link = entry.find(ATOM + "link")
        url = link.get("href", "").strip() if link is not None else ""
        if not url or url in by_url:
            continue
        title = (entry.findtext(ATOM + "title") or "").strip()
        updated = (entry.findtext(ATOM + "updated") or "").strip()

        primary_url = url.rsplit("/", 1)[0] + "/primary_doc.xml"
        time.sleep(REQUEST_GAP)
        try:
            details = parse_primary_doc(fetch(primary_url, user_agent))
        except Exception as exc:  # leave it out; it is retried on the next run
            print(f"  ! {title}: could not read primary_doc.xml ({exc})")
            continue

        by_url[url] = {"url": url, "title": title, "updated": updated, **details}
        added += 1

    cutoff = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)

    def recent(rec):
        try:
            return datetime.fromisoformat(rec["updated"]) >= cutoff
        except (KeyError, ValueError):
            return False

    filings = sorted((r for r in by_url.values() if recent(r)), key=lambda r: r["updated"], reverse=True)
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump({"source": FEED_URL, "filings": filings}, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"Added {added} new filings; formd.json now holds {len(filings)} (last {KEEP_DAYS} days)")


if __name__ == "__main__":
    main()
