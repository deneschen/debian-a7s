# a7s-fan — PWM fan control

## Hardware

Header J7 is a 3-pin, 0.8 mm fan connector (Radxa Cubie A7S schematic v1.10, sheet 16):

| Pin | Net | Function |
| --- | --- | --- |
| 1 | GND | ground |
| 2 | PJ27_PWM1-9 | PWM, through R81 (1 kOhm) |
| 3 | VCC5V0_SYS | 5 V |

The header has no tachometer. PJ27 carries PWM1 channel 9 (pin function value 3).
The PWM period is 25 us (40 kHz). On the test board the fan started from standstill
at a duty cycle of 50/255 and did not start at 25/255.

## Automatic control (default)

The kernel drives the fan as the `pwm-fan` cooling device of `cpul_thermal_zone` and
`cpub_thermal_zone`. Each zone has four active trips; the hotter zone sets the level:

| Trip | Level | Duty cycle |
| --- | --- | --- |
| below 50 degC | 0 | 0 (stopped) |
| 50 degC | 1 | 50/255 |
| 60 degC | 2 | 102/255 |
| 67 degC | 3 | 170/255 |
| 72 degC | 4 | 255/255 |

A level stays on until the zone falls 5 degC below its trip (trip hysteresis in the
step_wise governor), so the fan does not start and stop on sensor noise. The CPU
passive trip (frequency throttling) stays at 75 degC, the critical trip at 110 degC.

## Manual control

The hwmon device `pwmfan` has the standard `pwm1_enable` attribute:

| pwm1_enable | Mode |
| --- | --- |
| 2 | auto: the thermal governor sets the duty cycle (boot default) |
| 1 | manual: the value written to `pwm1` holds |
| 0 | full speed, no control |

A write to `pwm1` switches to manual mode. `a7s-fan` finds the hwmon device and
checks the readback:

    sudo a7s-fan status          # mode, PWM value, cooling level, fan trips, CPU temperatures
    sudo a7s-fan set 255         # manual, full speed
    sudo a7s-fan set 102         # manual, 40 %
    sudo a7s-fan set 0           # manual, stopped
    sudo a7s-fan auto            # back to the thermal governor

The same through sysfs (the hwmon number can change between boots):

    H=$(grep -l '^pwmfan$' /sys/class/hwmon/hwmon*/name | xargs dirname)
    echo 128 | sudo tee $H/pwm1          # manual
    echo 2 | sudo tee $H/pwm1_enable     # auto

## Limits

- Manual mode ends at the next reboot. Boot always starts in auto mode.
- In manual mode the fan does not follow the temperature. The kernel still throttles
  the CPUs at 75 degC and powers off at 110 degC.
- `a7s-fan set` refuses to run at or above 75 degC. `--force` overrides the refusal.
- The fan has no tachometer, so the fan speed cannot be read back.
