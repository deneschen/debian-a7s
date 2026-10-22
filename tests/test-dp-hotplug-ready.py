#!/usr/bin/env python3
"""Run real DP hotplug/detect C bodies with host mocks, not a board test."""

from pathlib import Path
import re
import resource
import subprocess
import tempfile
import unittest


SOURCE = (Path(__file__).resolve().parents[2] / "linux-5.15.147-a7s" /
          "bsp/drivers/drm/sunxi_drm_edp.c")


def function_body(source, name):
    match = re.search(
        r"(?:static\s+)?(?:enum\s+drm_connector_status|void|s32)\s+" +
        re.escape(name) + r"\s*\([^)]*\)\s*\{", source)
    if not match:
        raise AssertionError("function not found: " + name)
    # Ignore braces inside C strings/comments while retaining source offsets.
    stripped = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
                      lambda token: " " * len(token[0]), source, flags=re.S)
    opening = source.index("{", match.start())
    depth = 1
    for index in range(opening + 1, len(stripped)):
        depth += (stripped[index] == "{") - (stripped[index] == "}")
        if depth == 0:
            return source[match.start():index + 1]
    raise AssertionError("unclosed function: " + name)


PREAMBLE = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdio.h>

#define READ_ONCE(value) atomic_load_explicit(&(value), memory_order_relaxed)
#define smp_store_release(pointer, value) \
    atomic_store_explicit((pointer), (value), memory_order_release)
#define smp_load_acquire(pointer) \
    atomic_load_explicit((pointer), memory_order_acquire)
#define DRM_MODE_CONNECTOR_eDP 14
#define DRM_MODE_CONNECTOR_DisplayPort 10

enum drm_connector_status {
    connector_status_connected = 1,
    connector_status_disconnected = 2,
    connector_status_unknown = 3,
};
struct sunxi_drm_edp;
struct drm_connector { struct sunxi_drm_edp *owner; };
struct drm_device { struct sunxi_drm_edp *owner; };
struct sunxi_edp_output_desc {
    int connector_type;
    int (*plugin)(struct sunxi_drm_edp *);
    int (*plugout)(struct sunxi_drm_edp *);
};
struct edp_debug { unsigned int hpd_mask; };
struct sunxi_drm_edp {
    struct sunxi_edp_output_desc *desc;
    struct edp_debug edp_debug;
    struct { struct drm_device *drm_dev; struct drm_connector connector; } sdrm;
    bool hpd_state;
    atomic_bool hpd_state_now;
    atomic_bool sink_ready;
};
static struct sunxi_drm_edp *
drm_connector_to_sunxi_drm_edp(struct drm_connector *connector)
{
    return connector->owner;
}
static void drm_kms_helper_hotplug_event(struct drm_device *device);
"""


HARNESS = r"""
static bool caps_parsed;
static unsigned int lane_count;
static int expected_event;
static unsigned int events;

static int parse_caps(struct sunxi_drm_edp *edp)
{
    /* Model the monitor preempting the real plugin proc before parsing caps. */
    assert(atomic_load(&edp->hpd_state_now));
    assert(!caps_parsed);
    assert(drm_edp_connector_detect(&edp->sdrm.connector, false) ==
           connector_status_disconnected);
    caps_parsed = true;
    lane_count = 2;
    return 0;
}

static int discard_caps(struct sunxi_drm_edp *edp)
{
    assert(drm_edp_connector_detect(&edp->sdrm.connector, false) ==
           connector_status_disconnected);
    caps_parsed = false;
    lane_count = 0;
    return 0;
}

static void drm_kms_helper_hotplug_event(struct drm_device *device)
{
    int status = drm_edp_connector_detect(&device->owner->sdrm.connector, false);
    assert(status == expected_event);
    if (status == connector_status_connected)
        assert(caps_parsed && lane_count == 2);
    events++;
}

int main(void)
{
    struct sunxi_edp_output_desc desc = {
        .connector_type = DRM_MODE_CONNECTOR_DisplayPort,
        .plugin = parse_caps, .plugout = discard_caps,
    };
    struct sunxi_drm_edp edp = { .desc = &desc };
    struct drm_device device = { .owner = &edp };
    edp.sdrm.drm_dev = &device;
    edp.sdrm.connector.owner = &edp;
    atomic_init(&edp.hpd_state_now, true);
    atomic_init(&edp.sink_ready, false);

    for (unsigned int run = 0; run < 2; run++) {
        /* A repeated plugin must invalidate a previously published ready flag. */
        atomic_store(&edp.sink_ready, run != 0);
        expected_event = connector_status_connected;
        edp_hotplugin_proc(&edp);
        assert(atomic_load(&edp.sink_ready));
        assert(!edp.hpd_state); /* extcon reporting still owns processed HPD */

        expected_event = connector_status_disconnected;
        edp_hotplugout_proc(&edp);
        assert(!atomic_load(&edp.sink_ready));
        assert(!edp.hpd_state);
    }
    assert(events == 4);

    atomic_store(&edp.sink_ready, true);
    atomic_store(&edp.hpd_state_now, false);
    assert(drm_edp_connector_detect(&edp.sdrm.connector, false) ==
           connector_status_disconnected);

    /* Debug masks and internal eDP retain their original detection policy. */
    edp.edp_debug.hpd_mask = 0x11;
    edp.hpd_state = true;
    atomic_store(&edp.sink_ready, false);
    assert(drm_edp_connector_detect(&edp.sdrm.connector, false) ==
           connector_status_connected);
    edp.hpd_state = false;
    assert(drm_edp_connector_detect(&edp.sdrm.connector, false) ==
           connector_status_disconnected);
    desc.connector_type = DRM_MODE_CONNECTOR_eDP;
    assert(drm_edp_connector_detect(&edp.sdrm.connector, false) ==
           connector_status_connected);
    puts("DP hotplug ready: real C bodies PASS");
    return 0;
}
"""


class DisplayPortHotplugReadyTest(unittest.TestCase):
    def test_monitor_and_hotplug_callbacks_observe_capability_readiness(self):
        source = SOURCE.read_text()
        bodies = "\n\n".join(function_body(source, name) for name in (
            "drm_edp_connector_detect", "edp_hotplugin_proc", "edp_hotplugout_proc"))
        with tempfile.TemporaryDirectory(prefix="a7s-dp-ready-test-") as directory:
            directory = Path(directory)
            test_c = directory / "hotplug.c"
            test_c.write_text(PREAMBLE + "\n" + bodies + "\n" + HARNESS)
            program = directory / "hotplug"
            compiled = subprocess.run(
                ["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                 "-Wno-unused-parameter", str(test_c), "-o", str(program)],
                capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            completed = subprocess.run(
                [str(program)], cwd=directory, capture_output=True, text=True,
                preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_CORE, (0, 0)))
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("real C bodies PASS", completed.stdout)

    def test_power_reset_and_smooth_boot_boundaries_invalidate_readiness(self):
        source = SOURCE.read_text()
        invalidate = "smp_store_release(&drm_edp->sink_ready, false);"
        for function, first_mutation in (
                ("drm_dp_output_runtime_suspend", "edp_phy_enable(drm_edp, false)"),
                ("drm_dp_output_runtime_resume", "pm_runtime_get_sync(drm_edp->dev)"),
                ("drm_dp_output_soft_reset", "drm_dp_output_plugout(drm_edp)"),
                ("sunxi_edp_smooth_display_process", "drm_edp->hpd_state = true")):
            with self.subTest(function=function):
                body = function_body(source, function)
                self.assertIn(invalidate, body)
                self.assertLess(body.index(invalidate), body.index(first_mutation))

        smooth = function_body(source, "sunxi_edp_smooth_display_process")
        publish = "smp_store_release(&drm_edp->sink_ready, true);"
        self.assertIn(publish, smooth)
        self.assertGreater(smooth.index(publish), smooth.index("edp_update_capacity(drm_edp)"))
        self.assertGreater(smooth.index(publish), smooth.index("drm_edp->edp_core.edid = edid"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
