from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from desktop import WipCheck, open_java
from gerp_x11 import GerpDisplay, GerpError, GerpWindow


class FormsLaunchTest(unittest.TestCase):
    def test_publisher_warning_stops_launch_without_interacting_with_dialog(self):
        desktop = Mock()
        desktop.windows.return_value = set()
        desktop.windows_by_title.return_value = {42}
        with (
            TemporaryDirectory() as directory,
            patch("desktop.tempfile.gettempdir", return_value=directory),
            patch("desktop.subprocess.Popen") as launch,
            patch("desktop.subprocess.run", return_value=Mock(stdout="")),
            patch("desktop.close_java") as close_java,
        ):
            jnlp = Path(directory) / "forms.jnlp"
            jnlp.touch()
            with self.assertRaisesRegex(GerpError, "certificado de assinatura"):
                open_java(desktop, jnlp)

        desktop.windows_by_title.assert_called_once_with("Security Warning")
        desktop.open_window.assert_not_called()
        close_java.assert_called_once_with(launch.return_value)


class FormsWindowTest(unittest.TestCase):
    def test_recognizes_the_window_title_returned_as_bytes_on_xwayland(self):
        desktop = GerpDisplay.__new__(GerpDisplay)
        desktop.root = Mock()
        desktop.connection = Mock()
        desktop.windows_atom = 1
        desktop.title_atom = 2
        desktop.root.get_full_property.return_value.value = [42]
        window = desktop.connection.create_resource_object.return_value
        window.get_full_property.return_value.value = b"GERP Production"
        window.get_wm_class.return_value = ("sun-awt-X11-XFramePeer", "java-lang-Thread")

        self.assertEqual(desktop.windows(), {42})

    def test_focus_allows_forms_dialog_but_excludes_unrelated_window(self):
        desktop = Mock()
        frame = Mock(id=42)
        window = GerpWindow(desktop, frame)
        desktop.root.get_full_property.return_value.value = [51]
        dialog = desktop.connection.create_resource_object.return_value
        dialog.get_wm_transient_for.return_value = frame
        self.assertTrue(window.active())

        dialog.get_wm_transient_for.return_value = None
        self.assertFalse(window.active())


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

    def test_reads_complete_code_when_organizations_dialog_dulls_the_navigator_title(self):
        pilot = WipCheck(None, "NW4")
        with (
            patch.object(pilot, "label", side_effect=[None, (136, 78)]),
            patch("desktop.read_word", return_value="Navigator - SP INVM General User(Nw/4)"),
            patch("desktop.read_code", return_value="(NW4)"),
        ):
            self.assertEqual(pilot.navigator_organization(object()), "NW4")


class OrganizationSelectionTest(unittest.TestCase):
    def test_initial_inquiry_recognizes_slash_read_as_i(self):
        pilot = WipCheck(Mock())
        with (
            patch.object(pilot, "label", return_value=None),
            patch("desktop.read_word", return_value="Inquiry SIN (LG"),
        ):
            self.assertTrue(pilot.initial_inquiry(object()))

    def test_recognizes_organizations_title_without_navigator_text_in_crop(self):
        pilot = WipCheck(Mock(), "NW4")
        frame = object()
        with (
            patch.object(pilot, "navigator_organization", return_value="NW4") as navigator,
            patch.object(pilot, "label", side_effect=[None, (192, 195)]) as label,
        ):
            self.assertEqual(pilot.responsibility_organizations(frame), (192, 195))
            label.assert_called_with(frame, "Organizations", (149, 185, 247, 205))
            navigator.return_value = None
            label.reset_mock()
            self.assertIsNone(pilot.responsibility_organizations(frame))
            label.assert_not_called()

    def test_wrong_report_responsibility_stops_before_editing_receipt_dates(self):
        window = Mock()
        pilot = WipCheck(window, "NW1")
        with (
            patch.object(pilot, "report_organization", return_value="NW4"),
            patch.object(pilot, "replace") as replace,
        ):
            with self.assertRaisesRegex(GerpError, "responsabilidade NW4"):
                pilot.query("02-DEC-2026", "02-DEC-2026")
        replace.assert_not_called()
        window.click.assert_not_called()

    def test_reads_report_organization_when_the_first_crop_loses_characters(self):
        pilot = WipCheck(Mock(), "NW4")
        with (
            patch.object(pilot, "label", return_value=(51, 68)),
            patch("desktop.read_code", side_effect=["N4", "NW4"]),
        ):
            self.assertEqual(pilot.report_organization(object()), "NW4")

    def test_reads_report_organization_after_binarizing_antialiased_digits(self):
        pilot = WipCheck(Mock(), "NW8")
        with (
            patch.object(pilot, "label", return_value=(51, 68)),
            patch("desktop.read_code", side_effect=["N", "NW", "NW8)"]),
        ):
            self.assertEqual(pilot.report_organization(object()), "NW8")

    def test_reactivates_forms_before_looking_for_a_report_after_a_download(self):
        window = Mock()
        pilot = WipCheck(window)

        def starting_view():
            self.assertEqual(window.method_calls, [
                unittest.mock.call.activate(), unittest.mock.call.maximize(),
            ])
            return ("responsibility_organizations", None)

        with patch.object(pilot, "starting_view", side_effect=starting_view):
            pilot.open_report()

    def test_date_confirmation_retries_ocr_without_accepting_different_dates(self):
        pilot = WipCheck(Mock())
        with (
            patch.object(pilot, "text_line", return_value=""),
            patch("desktop.read_code", return_value="26-AUG-2026"),
        ):
            self.assertTrue(pilot.receipt_date_confirmed(object(), (0, 0, 90, 24), "26-AUG-2026"))
            self.assertFalse(pilot.receipt_date_confirmed(object(), (0, 0, 90, 24), "27-AUG-2026"))

    def test_retypes_only_the_receipt_date_forms_did_not_commit(self):
        pilot = WipCheck(Mock())
        with (
            patch.object(pilot, "replace") as replace,
            patch.object(pilot, "receipt_date_confirmed", side_effect=[False, True]),
            patch("desktop.wait_for", side_effect=[GerpError("data divergente"), True]),
        ):
            pilot.set_receipt_dates("01-DEC-2026", "02-DEC-2026")
        self.assertEqual(replace.call_args_list, [
            unittest.mock.call((150, 115), "01-DEC-2026"),
            unittest.mock.call((280, 115), "02-DEC-2026"),
            unittest.mock.call((150, 115), "01-DEC-2026"),
        ])

    def test_finds_form_functions_button_aligned_with_cancel(self):
        pilot = WipCheck(Mock())
        frame = object()
        with (
            patch.object(pilot, "functions_dialog", return_value=(120, 145)),
            patch.object(pilot, "icon", return_value=None),
            patch.object(pilot, "label", side_effect=[(490, 571), (301, 571)]) as label,
        ):
            self.assertEqual(pilot.functions_find(frame, (120, 145)), (301, 571))
        label.assert_called_with(frame, "Find", (90, 553, 478, 589))

    def test_finds_responsibility_button_by_text_if_icon_changes(self):
        pilot = WipCheck(Mock())
        with (
            patch.object(pilot, "replace"),
            patch.object(pilot, "responsibilities_dialog", return_value=(260, 190)),
            patch.object(pilot, "icon", return_value=None),
            patch.object(pilot, "label", side_effect=[(412, 520), (316, 520)]) as label,
        ):
            pilot.find_responsibility((260, 190), "%NW%")
        label.assert_called_with(pilot.window.image.return_value, "Find", (200, 502, 400, 538))
        pilot.window.click.assert_called_once_with((316, 520))

    def test_finds_button_by_text_on_the_cancel_row(self):
        pilot = WipCheck(None)
        frame = object()
        with (
            patch.object(pilot, "label", side_effect=[(354, 408), (212, 405)]) as label,
            patch.object(pilot, "icon", return_value=None) as icon,
        ):
            self.assertEqual(pilot.organization_find(frame, (166, 97)), (212, 405))

        label.assert_called_with(frame, "Find", (166, 391, 342, 425))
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
