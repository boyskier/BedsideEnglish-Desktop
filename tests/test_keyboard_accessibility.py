"""Keyboard-accessibility regressions for first-run controls."""

from unittest.mock import Mock

from app.ui.onboarding_window import OnboardingWindow
from app.ui.widgets import CollapsibleSection


class _FocusHost:
    def __init__(self, focused):
        self._focused = focused

    def focus_get(self):
        return self._focused


def _focused_control(widget_class: str):
    control = Mock()
    control.winfo_class.return_value = widget_class
    return control


def _wizard_with_focus(widget_class: str, step: int = 0):
    wizard = OnboardingWindow.__new__(OnboardingWindow)
    control = _focused_control(widget_class)
    wizard.win = _FocusHost(control)
    wizard._step = step
    wizard._start_demo_mode = Mock()
    wizard._save_keys_and_next = Mock()
    wizard._finish = Mock()
    return wizard, control


def test_enter_invokes_focused_help_button_instead_of_advancing():
    wizard, control = _wizard_with_focus("Button", step=0)

    assert wizard._on_return_key() == "break"

    control.invoke.assert_called_once_with()
    wizard._start_demo_mode.assert_not_called()


def test_enter_toggles_focused_privacy_checkbox_instead_of_finishing():
    wizard, control = _wizard_with_focus("TCheckbutton", step=2)

    assert wizard._on_return_key() == "break"

    control.invoke.assert_called_once_with()
    wizard._finish.assert_not_called()


def test_enter_on_key_entry_keeps_the_step_primary_shortcut():
    wizard, control = _wizard_with_focus("TEntry", step=1)

    assert wizard._on_return_key() == "break"

    control.invoke.assert_not_called()
    wizard._save_keys_and_next.assert_called_once_with()


def test_collapsible_header_supports_click_and_keyboard_activation():
    section = CollapsibleSection.__new__(CollapsibleSection)
    section._header = Mock()
    section.toggle = Mock()

    assert section._on_header_click() == "break"
    section._header.focus_set.assert_called_once_with()
    section.toggle.assert_called_once_with()

    section.toggle.reset_mock()
    assert section._on_header_key() == "break"
    section.toggle.assert_called_once_with()
