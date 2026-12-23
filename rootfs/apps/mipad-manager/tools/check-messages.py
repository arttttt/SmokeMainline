#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Validate MiPad Manager text and compile both message catalogs."""
import gettext
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

# Only visible argument positions. Icon names, action IDs, styles, D-Bus
# identifiers and hardware attribute names are part of the API.
VISIBLE = """
caption:1 set:2 button:1 ask:1 ask:2 ask:3 message:1 message:2 show_note:1 info:1 info:2 tile:4 tile:6 attach:3 units:1
g_set_application_name:1 g_application_add_main_option:6 gtk_window_set_title:2
gtk_file_dialog_set_title:1 gtk_label_new:1 gtk_label_set_text:2 gtk_label_set_markup:2
gtk_expander_new:1 gtk_expander_set_label:2 gtk_button_new_with_label:1 gtk_button_set_label:2 gtk_widget_set_tooltip_text:2
adw_preferences_group_set_title:2 adw_preferences_row_set_title:2
adw_alert_dialog_new:1 adw_alert_dialog_new:2
adw_alert_dialog_add_response:3 entry:2
adw_alert_dialog_add_responses:3 adw_alert_dialog_add_responses:5
adw_view_stack_add_titled_with_icon:4
""".split()


def check(output=None):
    messages = {}
    sources = sorted(str(p) for p in Path('.').rglob('*') if p.suffix in {'.hpp', '.cpp', '.cc', '.h'})
    extract = ['xgettext', '--language=C++', '--from-code=UTF-8', '--keyword']
    direct = subprocess.check_output(extract + ['--keyword=' + key for key in VISIBLE]
                                     + ['--omit-header', '-o', '-'] + sources)
    if direct:
        sys.stderr.buffer.write(direct)
        raise SystemExit('Move UI literals to po/en.po and po/ru.po and use a message ID.')
    with tempfile.TemporaryDirectory() as tmp:
        pot = Path(tmp) / 'keys.pot'
        subprocess.run(extract + ['--keyword=_', '--keyword=N_', '-o', pot] + sources, check=True)
        for lang in ('en', 'ru'):
            po = Path('po') / (lang + '.po')
            subprocess.run(['msgcmp', '--no-fuzzy-matching', po, pot], check=True)
            dest = Path(tmp) / (lang + '.mo')
            subprocess.run(['msgfmt', '--check', '-o', dest, po], check=True)
            with dest.open('rb') as f:
                catalog = gettext.GNUTranslations(f)._catalog
            catalog.pop('', None)
            messages[lang] = catalog
            for key, text in catalog.items():
                if not re.fullmatch(r'[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+', key):
                    raise SystemExit(f'{po}: expected a symbolic ID, found {key!r}')
                if not text.strip() or text == key:
                    raise SystemExit(f'{po}: missing translation for {key}')
                if text.count('%s') != int(key.startswith('unit.')):
                    raise SystemExit(f'{po}: incorrect placeholder count for {key}')
    en, ru = messages['en'], messages['ru']
    if not en or en.keys() != ru.keys():
        raise SystemExit('Expected matching English and Russian message IDs.')
    if output:
        with output.open('w', encoding='utf-8') as f:
            for key in sorted(en):
                values = (json.dumps(v, ensure_ascii=False) for v in (key, en[key], ru[key]))
                print('    {' + ', '.join(values) + '},', file=f)
    print(f'MiPad Manager: checked {len(en)} messages in English and Russian')


if __name__ == '__main__':
    check(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
