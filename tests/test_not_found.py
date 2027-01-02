"""A page address EWOK doesn't have: a page with a way back, never Flask's bare one."""

import pytest


@pytest.mark.parametrize("path", ["/nope", "/templates", "/template/", "/api", "/a/b/c?x=<b>"])
def test_an_unknown_page_says_so_and_links_to_both_pages(client, path):
    resp = client.get(path)
    assert resp.status_code == 404
    assert resp.mimetype == "text/html"
    body = resp.get_data(as_text=True)
    main = body[body.index("<main"):body.index("</main>")]
    assert "This page does not exist" in main
    assert 'href="/template"' in main and "Template designer" in main
    assert 'href="/"' in main and "Photo editor" in main
    assert 'class="ewok-nav"' in body and "data-roster-theme-toggle" in body
    assert 'aria-current="page"' not in body  # it is neither page


def test_an_unknown_api_path_still_answers_json(client):
    resp = client.get("/api/nope")
    assert resp.status_code == 404
    assert resp.get_json() == {"error": "EWOK has no such item."}


@pytest.mark.parametrize("path, name", [("/", "Photo"), ("/template", "Template")])
def test_the_pages_still_say_which_one_is_open(client, path, name):
    body = client.get(path).get_data(as_text=True)
    assert body.count('aria-current="page"') == 1
    assert f'aria-current="page">{name}</a>' in body
