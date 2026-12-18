"""Tests for loading and validating talks and config."""

import traceback
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cfp_voting.content.exceptions import ContentError
from cfp_voting.content.service import load_content
from tests.content.conftest import VALID_CONFIG, valid_talks

WriteTalks = Callable[[object], Path]
WriteConfig = Callable[[str], Path]

SPEAKER_NAME = "Dr. Invented Speaker"


class TestLoadTalks:
    """Loading and checking talks.json."""

    def test_valid_files_load_into_models(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """A valid talks file and config load, with times stored in UTC."""
        content = load_content(write_talks(valid_talks()), write_config(VALID_CONFIG))

        assert [talk.code for talk in content.talks] == ["T-001", "T-002", "T-003"]
        assert [talk.withdrawn for talk in content.talks] == [False, False, True]
        assert content.config.super_votes == 3
        assert content.config.opens_at == datetime(2027, 3, 1, 15, 0, tzinfo=UTC)
        assert content.config.closes_at == datetime(2027, 3, 16, 2, 0, tzinfo=UTC)
        assert content.config.opens_at is not None
        assert content.config.opens_at.utcoffset() == UTC.utcoffset(None)
        assert [question.id for question in content.config.questions] == ["first-timer", "workshops"]
        assert content.config.questions[0].detail is None
        assert content.config.questions[1].detail is not None

    def test_speakers_field_is_refused_without_its_value(
        self, write_talks: WriteTalks, write_config: WriteConfig
    ) -> None:
        """An unexpected field names the field and the talk, never the value, even in the chained error."""
        talks = valid_talks()
        talks[1]["speakers"] = SPEAKER_NAME

        with pytest.raises(ContentError) as raised:
            load_content(write_talks(talks), write_config(VALID_CONFIG))

        message = str(raised.value)
        assert "speakers" in message
        assert "talk 2" in message
        assert "talks.json" in message
        assert SPEAKER_NAME not in message
        full_traceback = "".join(traceback.format_exception(raised.value))
        assert SPEAKER_NAME not in full_traceback

    def test_duplicate_talk_code_names_the_code(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """Two talks with one code raise an error that names the code."""
        talks = valid_talks()
        talks[2]["code"] = "T-001"

        with pytest.raises(ContentError, match="T-001"):
            load_content(write_talks(talks), write_config(VALID_CONFIG))

    def test_talk_missing_a_field_names_the_field(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """A talk without a title names the talk and the missing field."""
        talks = valid_talks()
        del talks[0]["title"]

        with pytest.raises(ContentError, match=r"talk 1.*title"):
            load_content(write_talks(talks), write_config(""))

    def test_talks_file_that_is_not_a_list_is_refused(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """A talks file holding an object instead of a list raises an error."""
        with pytest.raises(ContentError, match=r"talks\.json.*list"):
            load_content(write_talks({"code": "T-001"}), write_config(""))

    def test_talk_that_is_not_an_object_is_refused(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """A talk entry that is a string names its position."""
        with pytest.raises(ContentError, match=r"talk 2"):
            load_content(write_talks([valid_talks()[0], "T-002"]), write_config(""))


class TestLoadConfig:
    """Loading and checking config.toml."""

    def test_duplicate_question_id_names_the_id(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """Two questions with one ID raise an error that names the ID."""
        config_text = VALID_CONFIG.replace('id = "workshops"', 'id = "first-timer"')

        with pytest.raises(ContentError, match=r"entry 2.*first-timer.*entry 1.*own id"):
            load_content(write_talks(valid_talks()), write_config(config_text))

    def test_blank_times_load_as_none(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """A blank opens_at or closes_at, or one left out, loads as None."""
        content = load_content(write_talks(valid_talks()), write_config('opens_at = ""\ncloses_at = ""\n'))
        assert content.config.opens_at is None
        assert content.config.closes_at is None

        content = load_content(write_talks(valid_talks()), write_config(""))
        assert content.config.opens_at is None
        assert content.config.closes_at is None

    def test_time_without_utc_offset_is_refused(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """A time with no UTC offset raises an error that names the field and the fix."""
        with pytest.raises(ContentError, match=r"opens_at.*UTC offset"):
            load_content(write_talks(valid_talks()), write_config("opens_at = 2027-03-01T09:00:00\n"))

        with pytest.raises(ContentError, match=r"closes_at.*UTC offset"):
            load_content(write_talks(valid_talks()), write_config('closes_at = "2027-03-01T09:00:00"\n'))

    @pytest.mark.parametrize(
        "time_line",
        [
            "opens_at = 20270301",
            "opens_at = 1.5",
            'opens_at = "20270301"',
            'opens_at = "-5"',
            'opens_at = "1.5"',
            "opens_at = true",
            "opens_at = 2027-03-01",
            "closes_at = 20270301",
            'closes_at = "20270301"',
        ],
        ids=[
            "int",
            "float",
            "digit-string",
            "negative-string",
            "decimal-string",
            "boolean",
            "local-date",
            "closes-int",
            "closes-digit-string",
        ],
    )
    def test_time_that_is_not_a_date_time_is_refused(
        self, write_talks: WriteTalks, write_config: WriteConfig, time_line: str
    ) -> None:
        """A number, a boolean, or a date with no time is never read as a time, and the error says what to write."""
        with pytest.raises(ContentError, match=r"(opens_at|closes_at).*UTC offset"):
            load_content(write_talks(valid_talks()), write_config(f"{time_line}\n"))

    @pytest.mark.parametrize(
        "closes_at",
        ["2027-03-01T09:00:00-06:00", "2027-03-01T08:00:00-06:00"],
        ids=["same-moment", "earlier"],
    )
    def test_closes_at_not_after_opens_at_is_refused(
        self, write_talks: WriteTalks, write_config: WriteConfig, closes_at: str
    ) -> None:
        """closes_at at or before opens_at raises an error."""
        config_text = f'opens_at = "2027-03-01T09:00:00-06:00"\ncloses_at = "{closes_at}"\n'

        with pytest.raises(ContentError, match="closes_at"):
            load_content(write_talks(valid_talks()), write_config(config_text))

    def test_missing_optional_settings_get_defaults(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """An empty config gets the spec's defaults and no questions."""
        config = load_content(write_talks(valid_talks()), write_config("")).config

        assert config.super_votes == 5
        assert config.stop_every == 20
        assert config.voters_per_ip == 10
        assert config.delete_ip_hashes_after_days == 7
        assert config.votes_per_minute == 60
        assert config.requests_per_minute == 600
        assert config.starts_per_hour == 60
        assert config.dashboard_failures_per_minute == 10
        assert config.questions == []

    def test_unknown_config_key_is_refused(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """A typo in config.toml raises an error that names the key."""
        with pytest.raises(ContentError, match=r"config\.toml.*super_vote"):
            load_content(write_talks(valid_talks()), write_config("super_vote = 3\n"))

    def test_unknown_question_key_is_refused(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """A typo inside a question names the question's position and the key."""
        config_text = '[[questions]]\nid = "a"\ntext = "Q"\nextra_note = "x"\n'

        with pytest.raises(ContentError, match=r"questions.*entry 1.*extra_note"):
            load_content(write_talks(valid_talks()), write_config(config_text))

    def test_question_with_the_removed_after_key_is_refused(
        self, write_talks: WriteTalks, write_config: WriteConfig
    ) -> None:
        """Questions always come first, so a config that times one with the old `after` key is refused by name."""
        config_text = '[[questions]]\nid = "a"\ntext = "Q"\nafter = 5\n'

        with pytest.raises(ContentError, match=r"config\.toml, questions, entry 1, after: unknown field; remove it"):
            load_content(write_talks(valid_talks()), write_config(config_text))

    @pytest.mark.parametrize("question_id", ["a/b", "a%2Fb", "a b", "a?b", "a#b", "é", "a.b"])
    def test_question_id_that_would_break_a_web_address_is_refused(
        self, write_talks: WriteTalks, write_config: WriteConfig, question_id: str
    ) -> None:
        """A question id is part of a vote's address, so only letters, digits, hyphens, and underscores pass."""
        config_text = f'[[questions]]\nid = "{question_id}"\ntext = "Q"\n'

        with pytest.raises(ContentError, match=r"questions, entry 1, id: .*letters, digits, hyphens, and underscores"):
            load_content(write_talks(valid_talks()), write_config(config_text))

    def test_question_id_of_letters_digits_hyphens_and_underscores_loads(
        self, write_talks: WriteTalks, write_config: WriteConfig
    ) -> None:
        """The ids the example file uses are allowed."""
        config_text = '[[questions]]\nid = "First_timer-2"\ntext = "Q"\n'

        content = load_content(write_talks(valid_talks()), write_config(config_text))

        assert content.config.questions[0].id == "First_timer-2"

    def test_zero_super_votes_is_refused(self, write_talks: WriteTalks, write_config: WriteConfig) -> None:
        """With no Can't miss it votes, the swap dialog would have nothing to offer."""
        with pytest.raises(ContentError, match=r"config\.toml, super_votes"):
            load_content(write_talks(valid_talks()), write_config("super_votes = 0\n"))


class TestLoadFiles:
    """Reading the files from disk."""

    def test_missing_files_are_refused(
        self, tmp_path: Path, write_talks: WriteTalks, write_config: WriteConfig
    ) -> None:
        """A missing talks file or config file names the path."""
        with pytest.raises(ContentError, match="nope.json"):
            load_content(tmp_path / "nope.json", write_config(""))

        with pytest.raises(ContentError, match="nope.toml"):
            load_content(write_talks(valid_talks()), tmp_path / "nope.toml")

    def test_malformed_files_are_refused(
        self, tmp_path: Path, write_talks: WriteTalks, write_config: WriteConfig
    ) -> None:
        """Broken JSON and broken TOML raise ContentError, not the parser's error."""
        bad_json = tmp_path / "bad.json"
        bad_json.write_text("[{", encoding="utf-8")

        with pytest.raises(ContentError, match=r"bad\.json"):
            load_content(bad_json, write_config(""))

        with pytest.raises(ContentError, match=r"config\.toml"):
            load_content(write_talks(valid_talks()), write_config("this is = = not toml"))

    def test_files_that_are_not_utf8_are_refused_with_their_names(
        self, tmp_path: Path, write_talks: WriteTalks, write_config: WriteConfig
    ) -> None:
        """A Latin-1 file raises ContentError that names the file and says to save it as UTF-8."""
        latin_talks = tmp_path / "latin.json"
        latin_talks.write_bytes('[{"code": "T-1", "title": "Caf\u00e9", "description": "x"}]'.encode("latin-1"))
        latin_config = tmp_path / "latin.toml"
        latin_config.write_bytes('[[questions]]\nid = "a"\ntext = "Caf\u00e9"\n'.encode("latin-1"))

        with pytest.raises(ContentError, match=r"latin\.json.*UTF-8"):
            load_content(latin_talks, write_config(""))

        with pytest.raises(ContentError, match=r"latin\.toml.*UTF-8"):
            load_content(write_talks(valid_talks()), latin_config)
