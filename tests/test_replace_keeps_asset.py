"""Replacing an asset (EWOK-123): the library has a file under the id at every
step, and a step that fails leaves the old one there."""

import contextlib
import os
import shutil
from unittest import mock

import pytest

import config
from tests.test_template_api import upload
from tests.test_trash_30_days import items, library, served
from views import template_api


def send(client, name):
    """A 20 px picture of the type its name says."""
    return upload(client, name, "JPEG" if name.endswith(".jpg") else "PNG", size=(20, 20))


def files():
    return sorted(n for n in os.listdir(config.TEMPLATE_ASSETS_FOLDER) if not n.startswith("."))


@contextlib.contextmanager
def steps(fail=lambda src, dst: False):
    """Every rename and move EWOK makes, with the library's files after each;
    one that fail() picks raises instead."""
    seen = []

    def watched(real):
        def step(src, dst, *args, **kwargs):
            if fail(str(src), str(dst)):
                raise OSError(28, "No space left on device")
            done = real(src, dst, *args, **kwargs)
            seen.append(files())
            return done
        return step

    with mock.patch.object(os, "replace", watched(os.replace)), \
            mock.patch.object(shutil, "move", watched(shutil.move)):
        yield seen


def into_library(_src, dst):
    return os.path.dirname(dst) == config.TEMPLATE_ASSETS_FOLDER


def test_a_rename_that_fails_leaves_the_old_asset_in_the_library(client):
    upload(client, "logo.png", size=(10, 10))
    old = served(client)
    with steps(fail=into_library), pytest.raises(OSError):
        upload(client, "logo.png", size=(20, 20))
    assert served(client) == old
    assert files() == ["logo.png"]
    assert items(client) == []  # it was not replaced, so nothing says it was


@pytest.mark.parametrize("new", ["logo.png", "logo.jpg"])
def test_the_id_always_has_a_file_while_it_is_replaced(client, new):
    upload(client, "logo.png", size=(10, 10))
    with steps() as seen:
        assert send(client, new).status_code == 201
    assert seen and all(any(n.startswith("logo.") and not n.endswith(".part") for n in now) for now in seen)
    assert files() == [new]
    (item,) = items(client)
    assert (item["slot"], item["width"]) == ("replaced", 10)


def test_an_old_file_of_the_other_type_that_can_not_move_stays_the_asset(client):
    upload(client, "logo.png", size=(10, 10))
    old = served(client)
    with steps(fail=lambda src, _dst: src.endswith("logo.png")), pytest.raises(OSError):
        send(client, "logo.jpg")
    assert served(client) == old
    assert files() == ["logo.png"] and library(client) == ["logo"]


@pytest.mark.parametrize("now", ["logo.png", "logo.jpg"])
def test_a_swap_from_the_trash_that_fails_leaves_the_asset_in_use(client, now):
    upload(client, "logo.png", size=(10, 10))
    send(client, now)
    (item,) = items(client)
    using = served(client)
    swap = f"/api/template/trash/{item['key']}/restore?swap=yes"
    with steps(fail=into_library), pytest.raises(OSError):
        client.post(swap)
    assert served(client) == using
    assert [i["key"] for i in items(client)] == [item["key"]]
    with steps() as seen:
        assert client.post(swap).get_json()["width"] == 10
    assert all(any(n.startswith("logo.") for n in now_there) for now_there in seen)
    assert files() == ["logo.png"]
    assert [i["width"] for i in items(client)] == [20]


def test_both_types_left_by_a_crash_are_one_asset_again_after_a_replace(client):
    upload(client, "logo.png", size=(10, 10))
    shutil.copy(template_api._asset_path("logo"), os.path.join(config.TEMPLATE_ASSETS_FOLDER, "logo.jpg"))
    send(client, "logo.jpg")
    assert files() == ["logo.jpg"]
    assert len(items(client)) == 2  # neither old file is lost
