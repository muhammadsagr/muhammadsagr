from types import SimpleNamespace

import pytest

from accounts.models import User
from projects.models import Membership, Project, Role

PASSWORD = "correct-horse-battery"


@pytest.fixture
def world(db):
    """مشروعان، ومستخدم لكل دور في الأول، ومستخدم في الثاني فقط."""
    one, two = (Project.objects.create(name=name) for name in ("One", "Two"))
    people = {
        name: User.objects.create_user(name, password=PASSWORD)
        for name in ("viewer", "editor", "outsider")
    }
    admin = User.objects.create_superuser("admin", password=PASSWORD)
    return SimpleNamespace(
        one=one,
        two=two,
        admin=admin,
        **people,
        viewer_member=Membership.objects.create(
            project=one, user=people["viewer"], role=Role.VIEWER
        ),
        editor_member=Membership.objects.create(
            project=one, user=people["editor"], role=Role.EDITOR
        ),
        outsider_member=Membership.objects.create(
            project=two, user=people["outsider"], role=Role.EDITOR
        ),
    )


@pytest.fixture
def login(client, world):
    def as_user(name):
        client.force_login(getattr(world, name))
        return client

    return as_user
