// SPDX-License-Identifier: GPL-2.0-or-later
// GNOME has one power button action for battery and external power. While
// external power is connected, replace "suspend" with a locked, dark screen.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {Extension, InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

function isPowerKey(event) {
    return event?.get_key_symbol() === Clutter.KEY_PowerOff;
}

export default class CablePowerExtension extends Extension {
    enable() {
        this._cancellable = new Gio.Cancellable();
        this._power = new Gio.Settings({schema_id: 'org.gnome.settings-daemon.plugins.power'});
        this._screensaver = new Gio.Settings({schema_id: 'org.gnome.desktop.screensaver'});
        this._lockdown = new Gio.Settings({schema_id: 'org.gnome.desktop.lockdown'});
        // OnBattery follows the fuel gauge and is late after an unplug.
        this._charger = this._watch(Gio.DBus.system, 'org.freedesktop.UPower',
            '/org/freedesktop/UPower/devices/line_power_bq24190_charger',
            'org.freedesktop.UPower.Device');
        this._display = this._watch(Gio.DBus.session, 'org.gnome.Mutter.DisplayConfig',
            '/org/gnome/Mutter/DisplayConfig', 'org.gnome.Mutter.DisplayConfig');

        this._idleMonitor = global.backend.get_core_idle_monitor();
        this._releaseWatch = 0;

        // The shell passes the key on to gnome-settings-daemon, which suspends.
        const extension = this;
        this._injections = new InjectionManager();
        this._injections.overrideMethod(Main.shellDBusService, '_emitAcceleratorActivated',
            original => function (...args) {
                if (extension._handlesKey())
                    extension._pressed();
                else
                    original.apply(this, args);
            });
    }

    disable() {
        this._forgetPress();
        this._idleMonitor = null;
        this._injections.clear();
        this._injections = null;
        this._cancellable.cancel();
        this._cancellable = null;
        this._power = null;
        this._screensaver = null;
        this._lockdown = null;
        this._charger = null;
        this._display = null;
    }

    _watch(connection, name, path, interfaceName) {
        const proxy = new Gio.DBusProxy({
            gConnection: connection,
            gName: name,
            gObjectPath: path,
            gInterfaceName: interfaceName,
        });
        proxy.init_async(GLib.PRIORITY_DEFAULT, this._cancellable, (_proxy, result) => {
            try {
                proxy.init_finish(result);
            } catch (e) {
                if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    logError(e, name);
            }
        });
        return proxy;
    }

    _handlesKey() {
        // An unknown power source keeps the normal action.
        return isPowerKey(Clutter.get_current_event()) &&
            this._power.get_string('power-button-action') === 'suspend' &&
            this._charger.get_cached_property('Online')?.unpack() === true &&
            Main.screenShield !== null;
    }

    _pressed() {
        // The press that wakes the screen must not turn it off again.
        if (this._display.get_cached_property('PowerSaveMode')?.unpack() > 0)
            return;

        this._waitForRelease();
    }

    // Releasing the key is activity too and would wake a dark screen. The
    // idle monitor reports it even when the key goes to an application.
    _waitForRelease() {
        this._forgetPress();
        this._releaseWatch = this._idleMonitor.add_user_active_watch(() => {
            const event = Clutter.get_current_event();
            if (event?.type() === Clutter.EventType.KEY_RELEASE && isPowerKey(event)) {
                this._forgetPress();
                this._darken();
            } else {
                this._waitForRelease(); // a repeat of the held key or a touch
            }
        });
    }

    _forgetPress() {
        if (this._releaseWatch)
            this._idleMonitor.remove_watch(this._releaseWatch);
        this._releaseWatch = 0;
    }

    // Skip the fade: any activity before its end would keep the screen on.
    _darken() {
        const shield = Main.screenShield;
        if (shield.active || shield.locked) {
            // The lock screen is up and lit. gnome-settings-daemon turns the
            // screen off when the shield becomes active, so repeat that.
            shield._setActive(false);
            shield._setActive(true);
        } else if (this._screensaver.get_boolean('lock-enabled') &&
            !this._lockdown.get_boolean('disable-lock-screen')) {
            shield.lock(false);
        } else {
            shield.activate(false);
        }
    }
}
