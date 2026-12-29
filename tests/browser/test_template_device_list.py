"""Template designer in a browser: a device list with inch marks, blank lines or a quote left open."""

import csv
import io

from tests.browser.test_template_fleet import designer  # noqa: F401


def load(page, tmp_path, text):
    path = tmp_path / "devices.csv"
    path.write_bytes(text.encode())
    page.set_input_files("#fleetFile", str(path))


def report(page, count):
    page.wait_for_function("(n) => document.querySelectorAll('#fleetSheet .tpl-fleet-pick').length === n"
                           " && document.querySelector('#fleetProgress').hidden", arg=count)
    with page.expect_download() as info:
        page.click("#fleetReport")
    return list(csv.DictReader(io.StringIO(open(info.value.path(), encoding="utf-8").read())))


def test_an_inch_mark_in_a_name_is_just_a_character(designer, tmp_path):  # noqa: F811
    page = designer
    sent = []
    page.on("request", lambda r: sent.extend(r.post_data_json["devices"])
            if r.url.endswith("/preview-batch") else None)
    load(page, tmp_path, 'device_name,serial_number\nLobby 55" TV,S1\nFront Desk iPad,S2\n'
                         'Boardroom 65" TV,S3\n"Lab ""A"", 2nd floor",S4\n')
    rows = report(page, 4)
    assert [(d["device_name"], d["serial_number"]) for d in sent] == [
        ('Lobby 55" TV', "S1"), ("Front Desk iPad", "S2"), ('Boardroom 65" TV', "S3"), ('Lab "A", 2nd floor', "S4")]
    assert [r["row"] for r in rows] == ["2", "3", "4", "5"]


def test_a_quote_left_open_is_said_with_its_line_and_nothing_is_checked(designer, tmp_path):  # noqa: F811
    page = designer
    load(page, tmp_path, 'device_name,serial_number\nLobby TV,S1\n\n"Front Desk iPad,S2\nBoardroom TV,S3\n')
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.includes('Not loaded')")
    said = page.text_content("#fleetStatus")
    assert "devices.csv" in said and "quote mark on line 4" in said
    assert page.locator("#fleetSheet .tpl-fleet-pick").count() == 0


def test_a_quote_that_swallowed_the_next_row_is_said_too(designer, tmp_path):  # noqa: F811
    page = designer
    load(page, tmp_path, 'device_name,serial_number\n"Lobby TV,S1\n"Front Desk iPad",S2\n')
    page.wait_for_function("document.querySelector('#fleetStatus').textContent.includes('Not loaded')")
    assert "quote mark on line 2" in page.text_content("#fleetStatus")


def test_blank_lines_and_long_fields_keep_the_reports_line_numbers_true(designer, tmp_path):  # noqa: F811
    page = designer
    load(page, tmp_path, 'device_name,asset_tag\r\nA,1\r\n\r\n,2\r\n"D\r\nupstairs",3\r\nE,4\r\n')
    rows = report(page, 4)
    assert [(r["row"], r["device_name"].split()[0]) for r in rows] == [
        ("2", "A"), ("4", "Device"), ("5", "D"), ("7", "E")]
    assert rows[1]["device_name"] == "Device 4"


def test_a_remembered_list_keeps_its_line_numbers(designer, tmp_path):  # noqa: F811
    page = designer
    load(page, tmp_path, "device_name\nA\n\nC\n")
    report(page, 2)
    page.click("#fleetRemember")
    page.reload()
    page.wait_for_selector("#previewImage:not([hidden])")
    page.click("#valuesSection > summary") if page.is_hidden("#fleetRememberedCheck") else None
    page.click("#fleetRememberedCheck")
    assert [r["row"] for r in report(page, 2)] == ["2", "4"]
