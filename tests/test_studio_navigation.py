from html.parser import HTMLParser

from fastapi.testclient import TestClient

from transcribe_local.server import app


class StudioNavigation(HTMLParser):
    def __init__(self):
        super().__init__()
        self.nav_pages = set()
        self.pages = set()
        self.ids = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        element_id = attrs.get("id")
        classes = attrs.get("class", "").split()
        if element_id:
            self.ids.append(element_id)
        if tag == "button" and "nav-item" in classes:
            self.nav_pages.add(attrs["data-page"])
        if tag == "section" and "page" in classes:
            assert attrs.get("aria-label")
            self.pages.add(element_id.removeprefix("page-"))


def test_studio_navigation_links_each_workspace_to_a_unique_labelled_section():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/")
    assert response.status_code == 200
    layout = StudioNavigation()
    layout.feed(response.text)
    assert layout.nav_pages == layout.pages == {"transcribe", "live", "library", "vocab", "settings"}
    assert len(set(layout.ids)) == len(layout.ids)
    assert {"live-start-btn", "library-search-input", "vocab-form", "settings-form", "st-clear-temp"} <= set(layout.ids)
