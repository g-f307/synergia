import unittest
from unittest.mock import Mock, patch

from desktop import WipCheck


class NavigatorOrganizationTest(unittest.TestCase):
    def test_reads_complete_organization_when_the_small_crop_loses_digits(self):
        pilot = WipCheck(None, "NW8")
        titles = (
            ("‘Navigator - SP INVM General User(NW8)", "NW8"),
            ("‘Navigator - SPINVM General UseriNW4)", "NW4"),
            ("‘Navigator - SP INVM General User(NW80)", "NW80"),
        )
        for title, organization in titles:
            with (
                self.subTest(organization=organization),
                patch.object(pilot, "label", return_value=(177, 78)),
                patch("desktop.read_word", return_value=title),
                patch("desktop.read_code", return_value="NW"),
            ):
                self.assertEqual(pilot.navigator_organization(object()), organization)


class OrganizationSelectionTest(unittest.TestCase):
    def test_finds_button_by_text_on_the_cancel_row(self):
        pilot = WipCheck(None)
        frame = object()
        with (
            patch.object(pilot, "label", side_effect=[(512, 510), (365, 510)]) as label,
            patch.object(pilot, "icon", return_value=None) as icon,
        ):
            self.assertEqual(pilot.organization_find(frame, (239, 105)), (365, 510))

        label.assert_called_with(frame, "Find", (324, 493, 459, 527))
        icon.assert_not_called()

    def test_does_not_click_find_after_the_selected_form_has_opened(self):
        window = Mock()
        pilot = WipCheck(window)
        form_opened = Mock(return_value=True)
        with (
            patch.object(pilot, "replace"),
            patch.object(pilot, "label", return_value=None),
            patch.object(pilot, "organization_find") as organization_find,
        ):
            pilot.select_organization((239, 105), "NW1", form_opened)

        form_opened.assert_called_once_with(window.image.return_value)
        organization_find.assert_not_called()
        window.click.assert_not_called()
