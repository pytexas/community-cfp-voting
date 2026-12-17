"""Tests for hashing client addresses."""

import hashlib
import hmac

from cfp_voting.abuse.service import hash_address
from cfp_voting.voting.cards import public_card_id
from cfp_voting.voting.models import CardKind

KEY = "k" * 32
OTHER_KEY = "o" * 32


class TestHashAddress:
    """An address becomes a keyed hash, and nothing else about it is kept."""

    def test_same_address_and_key_give_the_same_hash(self) -> None:
        """The hash is stable, so voters on one address can be counted."""
        assert hash_address("192.0.2.10", KEY) == hash_address("192.0.2.10", KEY)

    def test_a_different_key_gives_a_different_hash(self) -> None:
        """Without the key, the hash cannot be rebuilt from a guessed address."""
        assert hash_address("192.0.2.10", KEY) != hash_address("192.0.2.10", OTHER_KEY)

    def test_different_addresses_give_different_hashes(self) -> None:
        """Two IPv4 addresses are two hashes."""
        assert hash_address("192.0.2.10", KEY) != hash_address("192.0.2.11", KEY)

    def test_two_ipv6_addresses_in_one_slash_64_share_a_hash(self) -> None:
        """A home network hands out a whole /64, so the host part is dropped."""
        assert hash_address("2001:db8:1:2::1", KEY) == hash_address("2001:db8:1:2:ffff:eeee:dddd:cccc", KEY)

    def test_ipv6_addresses_in_different_slash_64s_do_not_share_a_hash(self) -> None:
        """The 64th bit still counts."""
        assert hash_address("2001:db8:1:2::1", KEY) != hash_address("2001:db8:1:3::1", KEY)

    def test_an_ipv6_address_is_the_same_in_any_spelling(self) -> None:
        """Compressed and expanded forms are one address."""
        assert hash_address("2001:db8::1", KEY) == hash_address("2001:0db8:0000:0000:0000:0000:0000:0001", KEY)

    def test_an_ipv4_mapped_ipv6_address_hashes_like_its_ipv4_address(self) -> None:
        """A dual-stack server can show an IPv4 client as ::ffff:a.b.c.d."""
        assert hash_address("::ffff:192.0.2.10", KEY) == hash_address("192.0.2.10", KEY)

    def test_the_hash_is_64_hex_characters_and_does_not_contain_the_address(self) -> None:
        """Nothing readable is left."""
        digest = hash_address("198.51.100.77", KEY)

        assert len(digest) == 64
        assert "198.51.100.77" not in digest
        assert digest != hashlib.sha256(b"198.51.100.77").hexdigest()
        assert set(digest) <= set("0123456789abcdef")

    def test_an_address_that_does_not_parse_is_hashed_as_text_and_does_not_raise(self) -> None:
        """A bad header must not crash a vote, and the raw text must not be kept."""
        digest = hash_address("not an address", KEY)

        assert len(digest) == 64
        assert "not an address" not in digest
        assert digest == hash_address("not an address", KEY)
        assert digest != hash_address("another bad one", KEY)

    def test_an_empty_address_does_not_raise(self) -> None:
        """A missing client address still gets a hash."""
        assert len(hash_address("", KEY)) == 64

    def test_the_input_has_its_own_prefix_so_card_ids_cannot_collide_with_it(self) -> None:
        """The same key makes public card IDs, so a talk code that looks like an address must differ."""
        talk_id = public_card_id(CardKind.TALK, "192.0.2.10", KEY)
        unprefixed = hmac.new(KEY.encode(), b"192.0.2.10", hashlib.sha256).hexdigest()
        talk_prefixed = hmac.new(KEY.encode(), b"talk:192.0.2.10", hashlib.sha256).hexdigest()

        digest = hash_address("192.0.2.10", KEY)

        assert digest != unprefixed
        assert digest != talk_prefixed
        assert talk_id[2:] == talk_prefixed[:16]
        assert not digest.startswith(talk_id[2:])
