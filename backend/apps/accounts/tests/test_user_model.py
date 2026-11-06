import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction

from apps.accounts.models import User


def test_project_uses_the_custom_user_model():
    assert get_user_model() is User


@pytest.mark.django_db
def test_create_user_stores_only_a_password_hash():
    user = User.objects.create_user(username="tester", password="a-long-test-password")

    user.refresh_from_db()
    assert user.password != "a-long-test-password"
    assert user.check_password("a-long-test-password")


@pytest.mark.django_db
def test_user_phone_is_optional_normalised_hashed_and_encrypted():
    no_phone = User.objects.create_user(username="staff1", password="x" * 12)
    with_phone = User.objects.create_user(
        username="seeker1", password="x" * 12, phone="98765 43210"
    )

    with connection.cursor() as cursor:
        cursor.execute("SELECT phone FROM accounts_user WHERE id = %s", [with_phone.pk])
        stored = cursor.fetchone()[0]
    with_phone.refresh_from_db()

    assert no_phone.phone is None
    assert no_phone.phone_hash is None
    assert with_phone.phone == "+919876543210"
    assert with_phone.phone_hash == User.hash_for("9876543210")
    assert "9876543210" not in stored


@pytest.mark.django_db
def test_two_users_cannot_share_a_phone_number():
    User.objects.create_user(username="a", password="x" * 12, phone="9876543210")

    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create_user(username="b", password="x" * 12, phone="+91 98765 43210")
