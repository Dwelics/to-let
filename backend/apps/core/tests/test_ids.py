from apps.core.ids import PUBLIC_ID_ALPHABET, PUBLIC_ID_LENGTH, new_public_id


def test_public_ids_are_random_and_use_the_safe_alphabet():
    ids = {new_public_id() for _ in range(200)}

    assert len(ids) == 200
    for value in ids:
        assert len(value) == PUBLIC_ID_LENGTH
        assert set(value) <= set(PUBLIC_ID_ALPHABET)
