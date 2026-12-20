import json
from unittest import mock
import requests
import falconebiz_client as fc

fc.time.sleep = lambda s: None

# ---------- offline parsing tests ----------
assert fc._parse_page_date("1 st April, 1998") == "1998-04-01"
assert fc._parse_page_date("30th September, 2016") == "2016-09-30"
assert fc._parse_page_date("23 rd June, 2026") == "2026-06-23"
assert fc._parse_page_date("2020-08-07T12:11:01+05:30") == "2020-08-07"
assert fc._parse_page_date("") is None and fc._parse_page_date(None) is None
assert fc._parse_rupees("₹2,00,000") == 200000
assert fc._parse_rupees("₹24,00,00,00,000") == 24000000000
assert fc._parse_rupees("") is None
print("ok parsing helpers")

MINIMAL = """
<html><head><script type="application/ld+json">
{"@context":"http://schema.org","@graph":[
 {"@type":"Organization","name": "ACME TEST PRIVATE LIMITED",
  "description":"ACME TEST PRIVATE LIMITED's last Annual General Meeting(AGM) was held on 2016-09-30, and the company last updated its financials on 2016-03-31.",
  "foundingDate":"1998-04-01",
  "address":{"@type":"PostalAddress","streetAddress":"1 Test Road 560032 In","postalCode":"560032"},
  "identifier":{"@type":"PropertyValue","propertyID":"CIN","value":"U12345KA1998PTC000001"}},
 {"@type":"WebPage","dateModified":"2020-08-07T12:11:01+05:30"}]}
</script></head><body>
<div class="hl-card"><div class="hl-label">Charges</div><div class="hl-value">3 active</div></div>
<h1>ACME TEST PRIVATE LIMITED / U12345KA1998PTC000001</h1>
<table><tr><td>CIN</td><td>U12345KA1998PTC000001</td></tr>
<tr><td>Company Status</td><td>Active</td></tr>
<tr><td>Registration Number</td><td>000001</td></tr>
<tr><td>Date of Incorporation</td><td>1<sup>st</sup> April, 1998</td></tr>
<tr><td>RoC</td><td>RoC-Bangalore</td></tr>
<tr><td>Company Age</td><td>28 years &amp; 1 day</td></tr>
<tr><td>Authorized Capital</td><td>₹2,00,000</td></tr>
<tr><td>Paid-up capital</td><td>₹1,09,100</td></tr>
<tr><td>Company Category</td><td>Company limited by Shares</td></tr>
<tr><td>Company Sub-Category</td><td>Non-govt company</td></tr>
<tr><td>Class of company</td><td>Private</td></tr>
<tr><td>Activity</td><td>Computer programming</td></tr>
<tr><td>Date of Last Annual General Meeting</td><td>30<sup>th</sup> September, 2016</td></tr>
<tr><td>Date of Latest Balance Sheet</td><td>31<sup>st</sup> March, 2016</td></tr></table>
<table><tr><td><strong>Email</strong></td><td><span id="com_email">INFO@EXAMPLE.COM</span></td></tr>
<tr><td><strong>Address</strong></td><td>1 Test Road <strong><a href="/company/560032.html">560032</a></strong> India</td></tr>
<tr><td><strong>Website</strong></td><td><a href="/login.php">CLICK HERE TO LOGIN AND UPDATE WEBSITE</a></td></tr>
<tr><td><strong>Contact Number</strong></td><td>9999999999</td></tr></table>
<div id="directors"><table><tbody>
<tr><td data-label="DIN"><a href="https://www.falconebiz.com/director/00000001/A-B">00000001</a></td>
<td data-label="Name">A B</td><td data-label="Designation">Director</td>
<td data-label="Appointment">19<sup>th</sup> June, 2021</td><td data-label="Contact"><a href="/login.php">KNOW MORE</a></td></tr>
</tbody></table></div>
<table><tr><td>GST Number</td><td>29ABCDE******* <a class="gold_button">UNLOCK NOW</a></td></tr>
<tr><td>PAN</td><td>ABCDE***** <a class="gold_button">UNLOCK NOW</a></td></tr>
<tr><td>State</td><td>Karnataka</td></tr><tr><td>Nature</td><td></td></tr>
<tr><td>Registration Date</td><td>1<sup>st</sup> July, 2017</td></tr></table>
<a href="/gst/GST-NUMBER-OF-ACME">SEE OTHER GST NUMBERS</a>
</body></html>
"""
prof = fc.parse_company_profile(MINIMAL)
assert list(prof.keys()) == fc.PROFILE_FIELDS, list(prof.keys())
assert prof["company_name"] == "ACME TEST PRIVATE LIMITED"
assert prof["cin"] == "U12345KA1998PTC000001"
assert prof["last_updated"] == "2020-08-07"
assert prof["company_status"] == "Active"
assert prof["authorized_capital"] == 200000 and prof["paid_up_capital"] == 109100
assert prof["financials_filed_date"] == "2016-03-31"
assert prof["active_charges"] == 3
assert prof["company_type"] == "Non-govt company"
assert prof["company_class"] == "Private"
assert prof["company_category"] == "Company limited by Shares"
assert prof["incorporation_date"] == "1998-04-01"
assert prof["registration_number"] == "000001"
assert prof["director_count"] == 1
assert prof["directors"][0] == {"din": "00000001", "name": "A B", "designation": "Director", "appointment_date": "2021-06-19", "profile_url": "https://www.falconebiz.com/director/00000001/A-B"}
assert prof["business_activity"] == "Computer programming"
assert prof["registered_office_address"] == "1 Test Road 560032 India"
assert prof["postal_code"] == "560032"
assert prof["last_agm_date"] == "2016-09-30" and prof["last_balance_sheet_date"] == "2016-03-31"
assert prof["contact_number"] == "9999999999"
assert prof["email"] == "INFO@EXAMPLE.COM"
assert prof["website"] is None
assert prof["gst_details"] == [{"gst_number": "29ABCDE*******", "pan": "ABCDE*****", "state": "Karnataka", "nature": None, "registration_date": "2017-07-01"}]
assert fc.find_gst_list_url(MINIMAL) == "https://www.falconebiz.com/gst/GST-NUMBER-OF-ACME"
print("ok profile parsing (synthetic)")

# --- LLP layout (LLP INFORMATION / PARTNERS tables) ---
LLP_MINIMAL = """
<html><head><script type="application/ld+json">
{"@context":"http://schema.org","@graph":[
 {"@type":"Organization","name":"ACME SERVICES LLP",
  "description":"ACME SERVICES LLP having CIN ADF-0001 is 6 days old company incorporated with MCA on 2026-12-14. This company is registered at Registrar of Companies(ROC), RoC-Haryana with a paid-up capital is ₹1,00,000. ACME SERVICES LLP company registration number is F-0001 and its Corporate Identification Number(CIN) provided from MCA is ADF-0001. As per MCA records ACME SERVICES LLP is involved in activities such as Information service activities. ACME SERVICES LLP's last updated its financials on N/A.",
  "foundingDate":"2026-12-14",
  "address":{"@type":"PostalAddress","streetAddress":"Shop No 14, Sector 88, Kheri Road, Faridabad, Haryana, India, 121002","postalCode":"121002"},
  "identifier":{"@type":"PropertyValue","propertyID":"LLPIN","value":"ADF-0001"}},
 {"@type":"WebPage","dateModified":"2026-12-15T01:12:38+05:30"}]}
</script></head><body>
<div class="hl-card"><div class="hl-label">Charges</div><div class="hl-value">0 active</div></div>
<div class="hl-card"><div class="hl-label">Directors</div><div class="hl-value">2</div></div>
<h1>ACME SERVICES LLP / ADF-0001</h1>
<table><tr><td>LLPIN</td><td><a href="/LLP/ACME-SERVICES-LLP-ADF-0001">ADF-0001</a></td></tr>
<tr><td>Company Status</td><td>Active</td></tr>
<tr><td>Date of Incorporation</td><td>14<sup>th</sup> December, 2026</td></tr>
<tr><td>RoC</td><td>RoC-Haryana</td></tr>
<tr><td>Company Age</td><td>6 days</td></tr>
<tr><td>Paid-up capital</td><td>₹1,00,000</td></tr>
<tr><td>Activity</td><td>Information service activities</td></tr>
<tr><td>Date of Latest Balance Sheet</td><td>N/A</td></tr></table>
<table><tr><td><strong>Email</strong></td><td><span id="com_email">*****care@gmail.com</span></td></tr>
<tr><td><strong>Address</strong></td><td>Shop No 14, Sector 88, Kheri Road, Faridabad, Haryana, India, <a href="/company/121002.html">121002</a>.<br>Region : <span>Faridabad</span></td></tr></table>
<div id="directors"><table><tbody>
<tr><td data-label="DIN"><a href="https://www.falconebiz.com/director/12105608/MANJU">12105608</a></td>
<td data-label="Name"><a href="https://www.falconebiz.com/director/12105608/MANJU">MANJU</a></td>
<td data-label="Designation">Designated Partner</td>
<td data-label="Appointment">14<sup>th</sup> December, 2026</td>
<td data-label="Contact"><a href="/login.php">KNOW MORE</a></td></tr>
<tr><td data-label="DIN"><a href="https://www.falconebiz.com/director/12105609/SUNNY-BHAGEL">12105609</a></td>
<td data-label="Name"><a href="https://www.falconebiz.com/director/12105609/SUNNY-BHAGEL">SUNNY BHAGEL</a></td>
<td data-label="Designation">Designated Partner</td>
<td data-label="Appointment">14<sup>th</sup> December, 2026</td>
<td data-label="Contact"><a href="/login.php">KNOW MORE</a></td></tr>
</tbody></table></div>
</body></html>
"""
llp = fc.parse_company_profile(LLP_MINIMAL)
assert list(llp.keys()) == fc.LLP_PROFILE_FIELDS, list(llp.keys())
assert llp["company_name"] == "ACME SERVICES LLP"
assert llp["llpin"] == "ADF-0001"
assert llp["last_updated"] == "2026-12-15"
assert llp["company_status"] == "Active"
assert llp["company_age"] == "6 days"
assert llp["authorized_capital"] is None
assert llp["paid_up_capital"] == 100000
assert llp["financials_filed_date"] is None
assert llp["active_charges"] == 0
assert llp["company_type"] == "LLP" and llp["company_class"] is None and llp["company_category"] is None
assert llp["incorporation_date"] == "2026-12-14"
assert llp["roc"] == "RoC-Haryana"
assert llp["registration_number"] == "F-0001"
assert llp["director_count"] == 2
assert llp["directors"][0] == {"din": "12105608", "name": "MANJU", "designation": "Designated Partner", "appointment_date": "2026-12-14", "profile_url": "https://www.falconebiz.com/director/12105608/MANJU"}
assert llp["directors"][1]["name"] == "SUNNY BHAGEL" and llp["directors"][1]["din"] == "12105609"
assert llp["business_activity"] == "Information service activities"
assert llp["registered_office_address"] == "Shop No 14, Sector 88, Kheri Road, Faridabad, Haryana, India, 121002"
assert llp["postal_code"] == "121002"
assert llp["last_agm_date"] is None and llp["last_balance_sheet_date"] is None
assert llp["contact_number"] is None and llp["website"] is None
assert llp["email"] == "*****care@gmail.com"
assert llp["gst_details"] == []
print("ok LLP profile parsing (synthetic)")

GST_LIST = """
<div class="content-box"><h1>GST Number of ACME TEST PRIVATE LIMITED in Karnataka</h1>
<table><tr><td>Company Name</td><td>ACME TEST PRIVATE LIMITED</td></tr>
<tr><td>GST Number</td><td>29ABCDE******* <a>UNLOCK NOW</a></td></tr><tr><td>PAN</td><td>ABCDE*****</td></tr>
<tr><td>State</td><td>Karnataka</td></tr><tr><td>Nature</td><td>Regular</td></tr>
<tr><td>Registration Date</td><td>1<sup>st</sup> July, 2017</td></tr></table>
<div class="content-box"><div class="sec-title"><h1>GST Number of ACME TEST PRIVATE LIMITED in Maharashtra</h1></div>
<table><tr><td>GST Number</td><td>27ABCDE*******</td></tr><tr><td>PAN</td><td>ABCDE*****</td></tr>
<tr><td>State</td><td>Maharashtra</td></tr><tr><td>Nature</td><td></td></tr>
<tr><td>Registration Date</td><td>6<sup>th</sup> November, 2023</td></tr></table></div></div>
"""
g = fc.parse_gst_list_page(GST_LIST)
assert len(g) == 2, g
assert g[0]["state"] == "Karnataka" and g[0]["nature"] == "Regular"
assert g[1]["state"] == "Maharashtra" and g[1]["registration_date"] == "2023-11-06"
prof2 = fc.parse_company_profile(MINIMAL, gst_list_html=GST_LIST)
assert len(prof2["gst_details"]) == 2
print("ok gst list parsing")

try:
    fc.parse_company_profile("<html><body>nothing</body></html>"); raise AssertionError("should fail")
except fc.ApiError as e:
    print("ok missing table ->", e)

# ---------- resolve_company_url ----------
s = mock.Mock(spec=requests.Session)
assert fc.resolve_company_url(s, "https://www.falconebiz.com/company/A-B-U1") == "https://www.falconebiz.com/company/A-B-U1"
assert fc.resolve_company_url(s, "company/A-B-U1") == "https://www.falconebiz.com/company/A-B-U1"
assert fc.resolve_company_url(s, "/company/A-B-U1") == "https://www.falconebiz.com/company/A-B-U1"
assert fc.resolve_company_url(s, "LLP/ACME-ADF-0001") == "https://www.falconebiz.com/LLP/ACME-ADF-0001"
assert fc.resolve_company_url(s, "/llp/ACME-ADF-0001") == "https://www.falconebiz.com/LLP/ACME-ADF-0001"
for bad in ("https://example.com/company/X", ""):
    try:
        fc.resolve_company_url(s, bad); raise AssertionError("should fail")
    except fc.InvalidQueryError: pass
# search fallback for "No Result Found"
s.request.return_value = type("R", (), {"status_code": 200, "text": "", "headers": {}, "json": lambda self=None: [{"value": "", "label": "No Result Found", "path": ""}]})()
try:
    fc.resolve_company_url(s, "UNKNOWNCOMPANY"); raise AssertionError("should fail")
except fc.InvalidQueryError as e:
    print("ok no result ->", e)
# search fallback picks exact CIN match and normalises path
class R2:
    status_code = 200; text = ""; headers = {}
    def json(self): return [{"value": "U100", "label": "AAA", "path": "company\\/AAA-U100"}, {"value": "U200", "label": "BBB", "path": "company\\/BBB-U200"}]
s.request.return_value = R2()
assert fc.resolve_company_url(s, "U200") == "https://www.falconebiz.com/company/BBB-U200"
assert fc.resolve_company_url(s, "something") == "https://www.falconebiz.com/company/AAA-U100"
print("ok resolve_company_url")

# ---------- HTTP error paths ----------
class FakeResp:
    def __init__(self, status=200, text="", payload=None, headers=None, bad_json=False):
        self.status_code = status; self.text = text; self._payload = payload
        self.headers = headers or {}; self._bad = bad_json
    def json(self):
        if self._bad: raise ValueError("no json")
        return self._payload

def session_with(*effects):
    s = mock.Mock(spec=requests.Session)
    s.request.side_effect = list(effects)
    return s

ok = lambda payload: FakeResp(200, json.dumps(payload), payload)

s = session_with(requests.Timeout("boom"), ok([{"value":"1","label":"X","path":"1/X"}]))
assert fc.fetch_company_suggestions(s, "infosys")[0]["label"] == "X" and s.request.call_count == 2
s = session_with(requests.Timeout("t1"), requests.Timeout("t2"), requests.Timeout("t3"))
try:
    fc.fetch_company_suggestions(s, "infosys"); raise AssertionError("fail")
except fc.FalconEbizError as e: assert "timed out" in str(e)
s = session_with(FakeResp(403, "<h1>403</h1>"))
try:
    fc.fetch_company_suggestions(s, "infosys"); raise AssertionError("fail")
except fc.HttpError as e: assert e.status == 403 and s.request.call_count == 1 and "WAF" in str(e)
s = session_with(FakeResp(200, "<html>LLP INFORMATION</html>"))
assert fc.fetch_company_page(s, "https://www.falconebiz.com/LLP/X") == "<html>LLP INFORMATION</html>"
print("ok LLP page marker")
# redirect on company page -> clean not-found error
s = session_with(FakeResp(302, "", headers={"Location": "https://www.falconebiz.com/"}))
try:
    fc.fetch_company_page(s, "https://www.falconebiz.com/company/NOPE"); raise AssertionError("fail")
except fc.InvalidQueryError as e: assert "redirected" in str(e); print("ok redirect ->", e)
# 200 page but homepage content -> ApiError
s = session_with(FakeResp(200, "<html>home page</html>"))
try:
    fc.fetch_company_page(s, "https://www.falconebiz.com/company/NOPE"); raise AssertionError("fail")
except fc.ApiError as e: print("ok layout ->", e)
# official API error object + success + headers
s = session_with(ok([{"error_code":"205","error_msg":"Access Denied - Invalid API"}]))
try:
    fc.fetch_official_api(s, "verify_gst", ("Gstin","24AAACA9580A1Z1"), "dummy", "example.com"); raise AssertionError("fail")
except fc.ApiError as e: assert "205" in str(e)
s = session_with(ok({"data":{"gstin":"24AAACA9580A1Z1"}}))
out = fc.fetch_official_api(s, "verify_gst", ("Gstin","24AAACA9580A1Z1"), "KEY", "example.com")
hdrs = s.request.call_args.kwargs["headers"]
assert hdrs["Authorization"] == "KEY" and hdrs["Gstin"] == "24AAACA9580A1Z1" and hdrs["Domain"] == "example.com"
print("ok HTTP error paths")
print("ALL V2 TESTS PASSED")
