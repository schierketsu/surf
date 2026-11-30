import unittest
import asyncio

from fastapi import HTTPException

from app import (BoardPatch, PARTICIPANT_COLORS, app, apply_patch, check_patch_locks,
                 empty_content, participant_color, set_selection)


class PatchTests(unittest.TestCase):
    def test_changes_to_different_objects_merge(self):
        content = empty_content()
        first = BoardPatch(changes={"texts": [{"id": "a", "html": "first"}]})
        second = BoardPatch(changes={"texts": [{"id": "b", "html": "second"}]})
        result = apply_patch(apply_patch(content, first), second)
        self.assertEqual({item["id"] for item in result["texts"]}, {"a", "b"})

    def test_removal_does_not_remove_other_objects(self):
        content = empty_content()
        content["stickers"] = [{"id": "a"}, {"id": "b"}]
        result = apply_patch(content, BoardPatch(removed={"stickers": ["a"]}))
        self.assertEqual(result["stickers"], [{"id": "b"}])

    def test_free_object_can_be_deleted_without_selection(self):
        content = empty_content()
        content["stickers"] = [{"id": "free"}]
        patch = BoardPatch(removed={"stickers": ["free"]})
        check_patch_locks(content, patch, {}, "first")
        self.assertEqual(apply_patch(content, patch)["stickers"], [])

    def test_other_participants_selection_still_blocks_deletion(self):
        content = empty_content()
        content["stickers"] = [{"id": "taken"}]
        patch = BoardPatch(removed={"stickers": ["taken"]})
        with self.assertRaises(HTTPException) as error:
            check_patch_locks(content, patch, {"taken": "second"}, "first")
        self.assertEqual(error.exception.status_code, 423)

    def test_html_is_cleaned_before_broadcast(self):
        content = apply_patch(empty_content(), BoardPatch(changes={"texts": [
            {"id": "a", "html": '<img src=x onerror=alert(1)><b>ok</b>'}]}))
        self.assertEqual(content["texts"][0]["html"], "<b>ok</b>")

    def test_participant_colors_use_drawing_palette_without_duplicates(self):
        self.assertNotIn("#272727", PARTICIPANT_COLORS)
        self.assertNotIn("#FFFFFF", PARTICIPANT_COLORS)
        members = []
        for _ in PARTICIPANT_COLORS:
            color = participant_color(members)
            self.assertNotIn(color, {member["color"] for member in members})
            members.append({"color": color})
        self.assertEqual({member["color"] for member in members}, set(PARTICIPANT_COLORS))


class SelectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.previous = (getattr(app.state, "rooms", None), getattr(app.state, "locks", None),
                         getattr(app.state, "room_lock", None))
        app.state.rooms = {"board": {}}
        app.state.locks = {}
        app.state.room_lock = asyncio.Lock()

    async def asyncTearDown(self):
        app.state.rooms, app.state.locks, app.state.room_lock = self.previous

    async def test_only_one_participant_can_select_an_object(self):
        self.assertIsNone(await set_selection("board", "first", ["text", "arrow"]))
        self.assertEqual(await set_selection("board", "second", ["text"]), "text")
        self.assertEqual(app.state.locks["board"], {"text": "first", "arrow": "first"})
        self.assertIsNone(await set_selection("board", "first", []))
        self.assertIsNone(await set_selection("board", "second", ["text"]))
        self.assertEqual(app.state.locks["board"], {"text": "second"})

    async def test_group_selection_is_atomic(self):
        await set_selection("board", "first", ["taken"])
        self.assertEqual(await set_selection("board", "second", ["free", "taken"]), "taken")
        self.assertNotIn("free", app.state.locks["board"])


if __name__ == "__main__":
    unittest.main()
