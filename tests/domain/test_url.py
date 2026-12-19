import pytest

from m365linux.domain.types import HandoffRejected, InvalidMailto, InvalidUrl, MailFields, OrgHosts, ServiceId
from m365linux.domain.url import (
    MAX_PARSE_URL,
    build_compose_url,
    document_service,
    download_address,
    host_in,
    is_allowed_scheme,
    is_secure_default,
    parse_mailto,
    parse_origin,
    parse_url,
    query_params,
    safe_links_target,
    sanitize_for_handoff,
    serialise,
    sharing_kind,
)

ORG = OrgHosts("contoso.sharepoint.com", "contoso-my.sharepoint.com")


class TestParseUrl:
    def test_canonical_https(self):
        u = parse_url("https://teams.microsoft.com/v2/?a=1#f")
        assert (u.scheme, u.host, u.port, u.path, u.query, u.fragment) == (
            "https", "teams.microsoft.com", 443, "/v2/", "a=1", "f")  # fmt: skip

    def test_empty_path_becomes_slash(self):
        assert parse_url("https://teams.microsoft.com").path == "/"

    def test_about_blank_and_srcdoc(self):
        assert parse_url("about:blank").path == "blank"
        assert parse_url("about:srcdoc").path == "srcdoc"

    @pytest.mark.parametrize(
        "raw",
        [
            "About:Blank",
            "about:blank#x",
            "about:blank?x",
            "about:config",
            "https://evil.com\\@teams.microsoft.com/",
            "https://teams.microsoft.com/\tx",
            "https://teams.microsoft.com/ x",
            "https://teams.microsoft.com/\nx",
            "https://täams.microsoft.com/",
            "https://teams.microsoft.com:99999/",
            "https://teams.microsoft.com:0/",
            "https://teams.microsoft.com:/",
            "https://teams.microsoft.com:44a/",
            "https://host../",
            "https://_x.com/",
            "https://-x.com/",
            "https://x-.com/",
            "https://%41.com/",
            "https://user@teams.microsoft.com/",
            "https://:pw@teams.microsoft.com/",
            "javascript:alert(1)",
            "data:text/html,hi",
            "blob:https://teams.microsoft.com/uuid",
            "HTTPS://teams.microsoft.com/",
            "https:///path",
            "https://[::1/",
            "https://[zz]/",
            "",
            "nocolon",
            "https://x.com/\x85",
            "https://x.com/caf\u00e9",
        ],
    )
    def test_rejects(self, raw):
        with pytest.raises(InvalidUrl):
            parse_url(raw)

    def test_too_long(self):
        with pytest.raises(InvalidUrl):
            parse_url("https://a.com/" + "a" * MAX_PARSE_URL)

    def test_long_sign_in_url_up_to_8k_is_accepted(self):  # security review item 4
        assert parse_url("https://login.microsoftonline.com/common/login?x=" + "a" * 5000).host

    @pytest.mark.parametrize("path", ["/a/./b", "/a/../b", "/..", "/."])
    def test_dot_segments_rejected(self, path):  # security review item 4
        with pytest.raises(InvalidUrl):
            parse_url("https://a.com" + path)

    def test_punycode_kept(self):
        assert parse_url("https://xn--tams-loa.example/").host == "xn--tams-loa.example"

    def test_trailing_dot_removed_once(self):
        assert parse_url("https://teams.microsoft.com./").host == "teams.microsoft.com"

    def test_host_lowercased(self):
        assert parse_url("https://Teams.Microsoft.COM/").host == "teams.microsoft.com"

    def test_ipv6_literal_parsed(self):
        u = parse_url("http://[::1]/")
        assert u.host == "[::1]" and u.port == 80

    def test_ipv6_with_port(self):
        assert parse_url("http://[::1]:8080/").port == 8080

    def test_explicit_port(self):
        assert parse_url("https://teams.microsoft.com:8443/").port == 8443

    def test_mailto(self):
        u = parse_url("mailto:a@b.com?subject=x")
        assert u.scheme == "mailto" and u.host == "" and u.query == "subject=x"

    def test_repr_hides_path_and_query(self):
        u = parse_url("https://teams.microsoft.com/secret/path?token=abc#frag")
        assert "secret" not in repr(u) and "token" not in str(u) and "teams.microsoft.com" in repr(u)

    def test_non_string(self):
        with pytest.raises(InvalidUrl):
            parse_url(None)  # type: ignore[arg-type]


def test_host_in_exact_only():
    u = parse_url("https://teams.microsoft.com/")
    assert host_in(u, frozenset({"teams.microsoft.com"}))
    assert not host_in(u, frozenset({"microsoft.com"}))
    assert not host_in(parse_url("https://a.teams.microsoft.com/"), frozenset({"teams.microsoft.com"}))


@pytest.mark.parametrize("raw,ok", [("https://a.com/", True), ("http://a.com/", True), ("mailto:a@b.com", True),
                                    ("file://host/x", False), ("smb://host/x", False), ("ms-word://host/x", False),
                                    ("wss://a.com/", False), ("about:blank", False)])  # fmt: skip
def test_allowed_scheme(raw, ok):
    assert is_allowed_scheme(parse_url(raw)) is ok


def test_secure_default():
    assert is_secure_default(parse_url("https://a.com/"))
    assert not is_secure_default(parse_url("http://a.com/"))
    assert not is_secure_default(parse_url("https://a.com:8443/"))


def test_query_split_before_decode():
    assert query_params("a=1%262&B=x") == [("a", "1&2"), ("b", "x")]


class TestMailto:
    def test_basic(self):
        m = parse_mailto("mailto:a@b.com")
        assert m.to == ("a@b.com",)

    def test_all_fields(self):
        m = parse_mailto("mailto:a@b.com,c@d.org?cc=e@f.com&bcc=g@h.com&subject=Hi%20there&body=Line")
        assert m.to == ("a@b.com", "c@d.org") and m.cc == ("e@f.com",) and m.bcc == ("g@h.com",)
        assert m.subject == "Hi there" and m.body == "Line"

    def test_uppercase_names(self):
        assert parse_mailto("mailto:a@b.com?BCC=g@h.com").bcc == ("g@h.com",)

    def test_injection_in_subject(self):
        m = parse_mailto("mailto:a@b.com?subject=a%26bcc%3Devil%40x.com")
        assert m.subject == "a&bcc=evil@x.com" and m.bcc == ()

    def test_attach_dropped(self):
        assert parse_mailto("mailto:a@b.com?attach=/etc/passwd") == MailFields(("a@b.com",))

    def test_controls_removed(self):
        m = parse_mailto("mailto:a@b.com?subject=a%0D%0Abcc:x%E2%80%AEz")
        assert "\r" not in m.subject and "\n" not in m.subject and "\u202e" not in m.subject

    def test_first_subject_only(self):
        assert parse_mailto("mailto:a@b.com?subject=1&subject=2").subject == "1"

    def test_invalid_address(self):
        with pytest.raises(InvalidMailto):
            parse_mailto("mailto:not-an-address")

    def test_too_many_recipients(self):
        with pytest.raises(InvalidMailto):
            parse_mailto("mailto:" + ",".join(f"u{i}@x.com" for i in range(21)))

    def test_not_mailto(self):
        with pytest.raises(InvalidMailto):
            parse_mailto("https://a.com/")

    def test_repr_hides_content(self):
        r = repr(parse_mailto("mailto:secret@x.com?subject=Salary"))
        assert "secret" not in r and "Salary" not in r


class TestCompose:
    T = "https://outlook.office.com/mail/deeplink/compose?to={to}&cc={cc}&bcc={bcc}&subject={subject}&body={body}"

    def test_encodes_everything(self):
        url = build_compose_url(self.T, MailFields(("a@b.com",), subject="x&y#z?=/{body}", body="b"))
        assert "x%26y%23z%3F%3D%2F%7Bbody%7D" in url and url.count("body=") == 1

    def test_round_trip(self):
        m = MailFields(("a@b.com",), ("c@d.com",), ("e@f.com",), "s s", "b&b")
        url = build_compose_url(self.T, m)
        params = dict(query_params(url.split("?", 1)[1]))
        assert params["subject"] == "s s" and params["body"] == "b&b" and params["bcc"] == "e@f.com"

    def test_oversize(self):
        with pytest.raises(InvalidMailto):
            build_compose_url(self.T, MailFields(("a@b.com",), body="é" * 1000))


class TestHandoff:
    def test_https_with_fragment(self):
        assert sanitize_for_handoff(parse_url("https://example.com/a?b=c#d")) == "https://example.com/a?b=c#d"

    def test_quotes_encoded(self):
        out = sanitize_for_handoff(parse_url('https://example.com/a"b<c>'))
        assert '"' not in out and "<" not in out

    def test_non_default_port_kept(self):
        assert sanitize_for_handoff(parse_url("https://example.com:8443/")) == "https://example.com:8443/"

    def test_mailto_rejected(self):
        with pytest.raises(HandoffRejected):
            sanitize_for_handoff(parse_url("mailto:a@b.com"))

    def test_long_teams_safe_links_page_handed_off_others_not(self):
        q = "?url=https%3A%2F%2Fexample.com%2F&pc=" + "a" * 3000
        page = "https://teams.public.onecdn.static.microsoft/evergreen-assets/safelinks/2/atp-safelinks.html" + q
        assert sanitize_for_handoff(parse_url(page)) == page
        with pytest.raises(HandoffRejected):
            sanitize_for_handoff(parse_url("https://example.com/" + q))


class TestSafeLinksTarget:
    PAGE = "https://teams.public.onecdn.static.microsoft/evergreen-assets/safelinks/2/atp-safelinks.html?url="

    def test_unwraps_the_chat_link_and_re_encodes_a_file_name(self):
        u = safe_links_target(
            parse_url(
                self.PAGE + "https%3A%2F%2Fcontoso.sharepoint.com%2FDocs%2FRapport%20%C3%A9t%C3%A9.xlsx&locale=en-us"
            )
        )
        assert u is not None and u.path == "/Docs/Rapport%20%C3%A9t%C3%A9.xlsx"
        assert document_service(u, ORG) is ServiceId.EXCEL

    @pytest.mark.parametrize(
        "raw",
        [
            "https://teams.public.onecdn.static.microsoft/other.html?url=https%3A%2F%2Fcontoso.sharepoint.com%2Fa.docx",
            "https://example.com/safelinks/x.html?url=https%3A%2F%2Fcontoso.sharepoint.com%2Fa.docx",
            PAGE + "javascript%3Aalert(1)",
            PAGE.replace("?url=", "?locale=en-us"),
        ],
    )
    def test_anything_else_is_not_unwrapped(self, raw):
        assert safe_links_target(parse_url(raw)) is None


class TestDocumentService:
    def test_docx_on_org(self):
        u = parse_url("https://contoso-my.sharepoint.com/personal/x/Documents/a.docx")
        assert document_service(u, ORG) is ServiceId.WORD

    def test_marker(self):
        assert document_service(parse_url("https://contoso.sharepoint.com/:x:/g/abc"), ORG) is ServiceId.EXCEL

    def test_doc_aspx_file_param(self):
        u = parse_url("https://contoso.sharepoint.com/_layouts/15/Doc.aspx?sourcedoc=x&file=deck.pptx")
        assert document_service(u, ORG) is ServiceId.POWERPOINT

    def test_foreign_tenant(self):
        assert document_service(parse_url("https://evil.sharepoint.com/a.docx"), ORG) is None

    def test_port(self):
        assert document_service(parse_url("https://contoso.sharepoint.com:8443/a.docx"), ORG) is None

    def test_non_document(self):
        assert document_service(parse_url("https://contoso.sharepoint.com/a.pdf"), ORG) is None

    def test_no_org(self):
        assert document_service(parse_url("https://contoso.sharepoint.com/a.docx"), None) is None


class TestOrigin:
    def test_normalised(self):
        o = parse_origin("https://Teams.Microsoft.com")
        assert str(o) == "https://teams.microsoft.com:443"

    def test_trailing_slash_ok(self):
        assert parse_origin("https://teams.microsoft.com/").host == "teams.microsoft.com"

    def test_with_path_rejected(self):
        with pytest.raises(InvalidUrl):
            parse_origin("https://teams.microsoft.com/x")

    def test_query_rejected(self):
        with pytest.raises(InvalidUrl):
            parse_origin("https://teams.microsoft.com?x")


OWN = OrgHosts("teamsite.contoso.com", "mydocs.contoso.com")


class TestDownloadAddress:
    """FN-URL-09 (ADR-0018): the address that makes the organisation's SharePoint send the file itself."""

    @staticmethod
    def addr(raw, org=OWN):
        a = download_address(parse_url(raw), org)
        return None if a is None else serialise(a)

    def test_sharing_link_gets_download_and_loses_web(self):
        site = "https://teamsite.contoso.com/:p:/r/sites/Sales/Shared%20Documents/Deck.pptx"
        assert self.addr(site + "?d=w1&csf=1&web=1") == site + "?d=w1&csf=1&download=1"
        mine = "https://mydocs.contoso.com/:x:/g/personal/a_contoso_com/EabcDEF"
        assert self.addr(mine + "?e=x1&download=0") == mine + "?e=x1&download=1"
        assert self.addr(mine) == mine + "?download=1"

    def test_folder_link_is_no_file(self):
        assert self.addr("https://teamsite.contoso.com/:f:/s/Sales/EabcDEF") is None
        assert sharing_kind(parse_url("https://teamsite.contoso.com/:f:/s/Sales/EabcDEF")) == "f"
        assert sharing_kind(parse_url("https://teamsite.contoso.com/sites/Sales")) is None

    def test_document_page_by_its_id(self):
        page = "https://teamsite.contoso.com/sites/Sales/_layouts/15/Doc.aspx?sourcedoc="
        assert self.addr(page + "%7B0a1b2c3d-1111-2222-3333-444455556666%7D&file=Deck.pptx&action=edit") == (
            "https://teamsite.contoso.com/sites/Sales/_layouts/15/download.aspx"
            "?UniqueId=0a1b2c3d-1111-2222-3333-444455556666"
        )
        assert self.addr(page + "%7Bnot-a-guid%7D&file=Deck.pptx") is None

    def test_file_path_by_its_address(self):
        assert self.addr("https://teamsite.contoso.com/sites/Sales/Shared%20Documents/Q4+Pl%C3%A4n.xlsx") == (
            "https://teamsite.contoso.com/sites/Sales/_layouts/15/download.aspx"
            "?SourceUrl=/sites/Sales/Shared%20Documents/Q4%2BPl%C3%A4n.xlsx"
        )
        assert self.addr("https://mydocs.contoso.com/personal/a_contoso_com/Documents/Notes.docx") == (
            "https://mydocs.contoso.com/personal/a_contoso_com/_layouts/15/download.aspx"
            "?SourceUrl=/personal/a_contoso_com/Documents/Notes.docx"
        )
        assert self.addr("https://teamsite.contoso.com/Shared%20Documents/x.pdf") == (
            "https://teamsite.contoso.com/_layouts/15/download.aspx?SourceUrl=/Shared%20Documents/x.pdf"
        )

    @pytest.mark.parametrize(
        ("raw", "org"),
        [
            ("https://teamsite.contoso.com/sites/Sales/SitePages/Home.aspx", OWN),  # a page, not a file
            ("https://teamsite.contoso.com/sites/Sales/Shared%20Documents/Forms/AllItems.aspx?id=x", OWN),
            ("https://fabrikam.sharepoint.com/:p:/s/x/Eabc", OWN),  # another organisation's
            ("http://teamsite.contoso.com/:p:/s/x/Eabc", OWN),
            ("https://teamsite.contoso.com/:p:/s/x/Eabc", None),
        ],
    )
    def test_no_address(self, raw, org):
        assert self.addr(raw, org) is None
