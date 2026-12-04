"""向后兼容垫片。

旧代码（或外部引用）仍可 `from cps.simulator import X`，实际转发到当前激活的驱动。
新代码请统一 `from cps import X`。

真正的仿真实现已迁移到 cps/drivers/simulator_driver.py。
"""

from cps import (  # noqa: F401
    CONTROLLER_STATES,
    DEVICE_LABELS,
    DEVICE_TYPES,
    DISPLAY_STATES,
    MICROPHONE_STATES,
    SPEAKER_STATES,
    VALID_COMMANDS,
    get_driver,
    health_check,
    init_room_devices,
    list_events,
    on_song_finish,
    on_song_start,
    perceive_room,
    read_all,
    read_device,
    send_command,
    start_alarm_daemon,
)
