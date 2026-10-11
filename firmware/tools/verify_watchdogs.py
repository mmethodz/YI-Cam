"""Execute the pinned ARM watchdog callers with modeled LAN/clock boundaries.

No camera or host command is run. Both watchdog loops, their counters, and the
stock Wi-Fi probe execute as ARM code. This does not emulate the Wi-Fi driver.
"""
from __future__ import annotations

from verify_local import Arm, REGS, STACK, STOP
from unicorn.arm_const import UC_ARM_REG_SP, UC_ARM_REG_LR
from workshop import require


class Watchdogs:
    def __init__(self, data, healthy=lambda seconds: True, *, supplicant=True,
                 completed=True, has_ip=True, command_error=False):
        self.arm = m = Arm(data)
        self.seconds, self.horizon = 0, 3700
        self.healthy = healthy
        self.supplicant, self.completed = supplicant, completed
        self.has_ip, self.command_error = has_ip, command_error
        self.events, self.states, self.probes = [], [], 0
        self.stopped = False
        for name in ('printf', 'prctl', 'getpid'):
            m.handlers[name] = lambda a: 0
        m.handlers['syscall'] = self.syscall
        m.handlers['sleep'] = self.sleep
        m.handlers['__aeabi_idivmod'] = self.divmod
        m.handlers['strstr'] = self.strstr
        m.handlers['yi_p2p_login_status_check'] = self.cloud_status
        m.handlers['yi_p2p_listen_break'] = self.listen_break
        m.handlers['pthread_exit'] = self.thread_exit
        m.handlers[m.symbols['sysTime']] = lambda a: a.ret(self.seconds)
        for address in (0x4a8d8, 0x4ab10, 0x28598):
            m.handlers[address] = lambda a: a.ret(0)
        m.handlers[0x5e050] = self.command
        m.handlers[0x7f0f4] = self.ip_address
        m.handlers[0x3a8f8] = lambda a: a.ret(a.put(0x70001000, b'TestSSID\0'))
        m.handlers[0x3f3c8] = self.camera_state
        m.handlers[0x255e8] = self.wifi_restart
        # A configured, initialized camera. No vendor login, no local viewer.
        m.word(0xb0bd4, 1)
        m.word(0xb0c88, 1)
        m.word(0x4b226c, 0)

    def syscall(self, m):
        require(m.reg(0) == 224, 'Unexpected watchdog syscall')
        return 123

    def divmod(self, m):
        q, r = divmod(m.reg(0), m.reg(1))
        m.u.reg_write(REGS[1], r)
        return q

    def strstr(self, m):
        offset = m.cstr(m.reg(0)).find(m.cstr(m.reg(1)))
        return 0 if offset < 0 else m.reg(0) + offset

    def command(self, m):
        command = m.cstr(m.reg(0))
        result, status = b'', 0
        if command == b'ifconfig | grep wlan0':
            result = b'wlan0'
        elif command == b'ps | grep -v grep | grep wpa_supplicant':
            self.probes += 1
            result = b'wpa_supplicant' if self.supplicant else b''
        elif command == b'wpa_cli -i wlan0 status':
            result = (b'wpa_state=COMPLETED' if self.healthy(self.seconds) and self.completed
                      else b'wpa_state=DISCONNECTED')
            status = -1 if self.command_error else 0
        else:
            raise ValueError('Unmodeled watchdog command: ' + repr(command))
        require(m.reg(2) > len(result), 'Probe buffer too small')
        m.put(m.reg(1), result + b'\0')
        m.ret(status)

    def ip_address(self, m):
        require(m.cstr(m.reg(0)) == b'wlan0', 'Unexpected probe interface')
        m.put(m.reg(1), b'192.168.1.20\0' if self.has_ip else b'\0')
        m.ret(0)

    def cloud_status(self, m):
        m.put(m.reg(0), b'\0')  # Out-parameter, NOT a boolean return value.
        return 0

    def stop(self):
        self.stopped = True
        self.arm.u.emu_stop()

    def sleep(self, m):
        require(m.reg(0) in (5, 10, 30), 'Unexpected watchdog wait')
        self.seconds += m.reg(0)
        if self.seconds >= self.horizon:
            self.stop()
        return 0

    def camera_state(self, m):
        self.states.append(m.reg(0))
        m.ret(0)

    def wifi_restart(self, m):
        self.events.append('wifi restart')
        self.stop()
        m.ret(0)

    def listen_break(self, m):
        self.events.append('listener teardown')
        self.stop()
        return 0

    def thread_exit(self, m):
        self.events.append('thread exit')
        self.stop()
        return 0

    def run(self, entry):
        m = self.arm
        m.u.reg_write(UC_ARM_REG_SP, STACK)
        m.u.reg_write(UC_ARM_REG_LR, STOP)
        m.u.emu_start(entry, STOP, count=2_000_000)
        require(self.stopped, 'Watchdog execution exceeded instruction limit')
        # These infinite threads stop only at a modeled boundary; their original
        # stack frames must still be balanced there, including after 1h of loops.
        frame = {0x25690: 0x448, 0x2c21c: 0x28}[entry]
        require(m.u.reg_read(UC_ARM_REG_SP) == STACK - frame, 'Watchdog stack drift')
        return self.events


def checks(data):
    passed = []
    # Execute the original local probe, including its success/failure contract.
    for name, options, expected in [
        ('associated with IP', {}, 1),
        ('supplicant absent', {'supplicant': False}, 0),
        ('not associated', {'completed': False}, 0),
        ('no IP address', {'has_ip': False}, 0),
        ('status command error', {'command_error': True}, 0),
    ]:
        model = Watchdogs(data, **options)
        require(model.arm.run(0x25364) == expected, 'Wi-Fi probe: ' + name)
        passed.append('Wi-Fi probe: ' + name)

    for name, entry, failure in [
        ('network watchdog', 0x25690, 'wifi restart'),
        ('listener watchdog', 0x2c21c, 'listener teardown'),
    ]:
        model = Watchdogs(data)
        require(model.run(entry) == [] and model.probes >= 100,
                name + ' disrupted healthy LAN without vendor login')
        passed.append(name + ': healthy idle LAN, no cloud, over one simulated hour')
        for cause, options in [('association loss', {'healthy': lambda _: False}),
                               ('missing IP', {'has_ip': False})]:
            model = Watchdogs(data, **options)
            require(model.run(entry) == [failure], name + ' lost real link recovery: ' + cause)
            passed.append(name + ': retains recovery for ' + cause)
        model = Watchdogs(data, healthy=lambda t: not 100 <= t % 180 < 125)
        require(model.run(entry) == [], name + ' failed to clear transient failure counter')
        passed.append(name + ': repeated brief association losses clear the failure counter')

    model = Watchdogs(data)
    model.arm.put(0x4b2270, b'\1')
    require(model.run(0x2c21c) == ['thread exit'] and model.probes == 0,
            'Listener watchdog ignored normal shutdown')
    passed.append('listener watchdog: normal shutdown flag still exits the worker')

    # Negative controls use the same image with just these call sites restored.
    # They must reproduce both bugs; otherwise the model is not testing the fix.
    for name, entry, offset, original, failure in [
        ('network', 0x25690, 0x1dae0, '9afeffeb', 'wifi restart'),
        ('listener', 0x2c21c, 0x24278, '32beffeb0f70dde5', 'listener teardown'),
    ]:
        control = bytearray(data)
        control[offset:offset + len(original) // 2] = bytes.fromhex(original)
        model = Watchdogs(bytes(control))
        require(model.run(entry) == [failure] and 300 <= model.seconds <= 320,
                name + ' negative control did not reproduce cloud-dependent reset')
        passed.append(name + ': original caller reproduces teardown after about five minutes')
    return passed
