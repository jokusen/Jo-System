import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).parents[1]
SOURCE = (ROOT / "main" / "calcam.c").read_text(encoding="utf-8")
BENCH = (ROOT / "tools" / "bench_test.py").read_text(encoding="utf-8")
WORKFLOW = (ROOT.parents[2] / ".github" / "workflows" / "calcam-firmware.yml").read_text(encoding="utf-8")


class FirmwareContractTest(unittest.TestCase):
    def test_protocol_and_routes(self):
        for token in (
            "JOLIGHT_CALCAM_DISCOVER_V1",
            "jolight-calcam-v1",
            '"/api/v1/status"',
            '"/api/v1/control"',
            '"/api/v1/calbox/auto"',
            '"/api/v1/calbox/lock"',
            '"/capture.jpg"',
            '"/stream"',
            '"/api/v1/wifi"',
        ):
            self.assertIn(token, SOURCE)

    def test_xiao_sense_pin_map(self):
        expected = {
            "pin_xclk": 10, "pin_d0": 15, "pin_d1": 17, "pin_d2": 18,
            "pin_d3": 16, "pin_d4": 14, "pin_d5": 12, "pin_d6": 11,
            "pin_d7": 48, "pin_vsync": 38, "pin_href": 47, "pin_pclk": 13,
            "pin_sccb_sda": 40, "pin_sccb_scl": 39,
        }
        for name, pin in expected.items():
            self.assertRegex(SOURCE, rf"\.{name}\s*=\s*{pin}\b")

    def test_servers_are_separate_and_bounded(self):
        self.assertIn("#define CONTROL_PORT 80", SOURCE)
        self.assertIn("#define STREAM_PORT 81", SOURCE)
        self.assertGreaterEqual(SOURCE.count("httpd_start("), 2)
        self.assertIn("cfg.send_wait_timeout = 5", SOURCE)
        self.assertIn("cfg.recv_wait_timeout = 5", SOURCE)
        self.assertIn("cfg.task_priority = CONTROL_HTTP_PRIORITY", SOURCE)
        self.assertIn("cfg.core_id = CONTROL_HTTP_CORE", SOURCE)
        self.assertIn("cfg.task_priority = STREAM_HTTP_PRIORITY", SOURCE)
        self.assertIn("cfg.core_id = STREAM_HTTP_CORE", SOURCE)
        self.assertIn("#define CONTROL_MAX_OPEN_SOCKETS 7", SOURCE)
        self.assertIn("cfg.max_open_sockets = CONTROL_MAX_OPEN_SOCKETS", SOURCE)
        self.assertIn("cfg.max_open_sockets = 1", SOURCE)
        self.assertIn("cfg.lru_purge_enable = false", SOURCE)
        self.assertIn("cfg.send_wait_timeout = 2", SOURCE)
        self.assertIn("#define STREAM_FRAME_DELAY_MS 100", SOURCE)

    def test_stream_uses_ov3660_safe_capture_without_holding_lock_during_send(self):
        self.assertRegex(SOURCE, r"\.fb_count\s*=\s*1\b")
        self.assertRegex(SOURCE, r"\.fb_location\s*=\s*CAMERA_FB_IN_PSRAM\b")
        self.assertRegex(SOURCE, r"\.grab_mode\s*=\s*CAMERA_GRAB_WHEN_EMPTY\b")

        handler = SOURCE.split("static esp_err_t stream_handler", 1)[1]
        handler = handler.split("static bool valid_credential", 1)[0]
        captured = handler.index("camera_fb_t *fb = capture()")
        release = handler.index("xSemaphoreGive(camera_lock)", captured)
        first_send = handler.index("httpd_resp_send_chunk")
        framebuffer_return = handler.index("copy_and_release_frame(fb")
        self.assertLess(release, first_send)
        self.assertLess(framebuffer_return, release)
        self.assertLess(framebuffer_return, first_send)
        self.assertIn("heap_caps_malloc", SOURCE)
        self.assertIn("free(jpeg)", handler)
        self.assertIn('"\\r\\n--frame\\r\\n"', handler)
        self.assertIn("Content-Length: %u\\r\\n\\r\\n", handler)
        self.assertIn("STREAM_FRAME_DELAY_MS", handler)

    def test_capture_releases_camera_lock_before_network_send(self):
        handler = SOURCE.split("static esp_err_t capture_handler", 1)[1]
        handler = handler.split("static esp_err_t stream_handler", 1)[0]
        self.assertLess(handler.index("xSemaphoreGive(camera_lock)"), handler.index("httpd_resp_send("))
        captured = handler.index("camera_fb_t *fb = capture()")
        release = handler.index("xSemaphoreGive(camera_lock)", captured)
        self.assertLess(handler.index("copy_and_release_frame(fb"), release)
        self.assertLess(handler.index("copy_and_release_frame(fb"), handler.index("httpd_resp_send("))
        self.assertIn("free(jpeg)", handler)

    def test_all_camera_handler_locks_are_bounded(self):
        self.assertIn("#define CAMERA_LOCK_MS 250", SOURCE)
        self.assertIn("static bool take_camera_lock", SOURCE)
        self.assertNotIn("portMAX_DELAY", SOURCE)

    def test_jolight_aliases_and_strict_numeric_parsing(self):
        for token in ('"aec_value"', '"exposure"', '"agc_gain"', '"gain"'):
            self.assertIn(token, SOURCE)
        self.assertIn("parse_int_strict", SOURCE)
        self.assertIn("strtol(", SOURCE)
        self.assertNotIn("atoi(", SOURCE)
        self.assertRegex(SOURCE, r'!strcmp\(var, "aec_value"\)\s*\|\|\s*!strcmp\(var, "exposure"\)')
        self.assertRegex(SOURCE, r'!strcmp\(var, "agc_gain"\)\s*\|\|\s*!strcmp\(var, "gain"\)')

    def test_sensor_control_domains_are_explicit_and_fail_closed(self):
        for token in (
            "#define QUALITY_MIN 0",
            "#define QUALITY_MAX 63",
            "#define AEC_VALUE_MIN 0",
            "#define AEC_VALUE_MAX 1200",
            "#define AGC_GAIN_MIN 0",
            "#define AGC_GAIN_MAX 30",
        ):
            self.assertIn(token, SOURCE)
        handler = SOURCE.split("static esp_err_t control_handler", 1)[1]
        handler = handler.split("static esp_err_t service_unavailable", 1)[0]
        self.assertIn('!strcmp(var, "aec") && in_range(effective, 0, 1)', handler)
        self.assertIn('!strcmp(var, "agc") && in_range(effective, 0, 1)', handler)
        self.assertIn('!strcmp(var, "awb") && in_range(effective, 0, 1)', handler)
        self.assertIn("in_range(effective, QUALITY_MIN, QUALITY_MAX)", handler)
        self.assertIn("in_range(effective, AEC_VALUE_MIN, AEC_VALUE_MAX)", handler)
        self.assertIn("in_range(effective, AGC_GAIN_MIN, AGC_GAIN_MAX)", handler)
        self.assertIn("reported_value != effective", handler)
        self.assertIn('cJSON_AddNumberToObject(j, "value", reported_value)', handler)

    def test_framesize_state_is_truthful_and_recovery_preserves_it(self):
        self.assertIn("active_framesize", SOURCE)
        self.assertIn("framesize_t requested_framesize = active_framesize", SOURCE)
        self.assertIn("camera_config.frame_size = FRAMESIZE_SVGA", SOURCE)
        self.assertIn("sensor->set_framesize(sensor, requested_framesize)", SOURCE)
        self.assertIn("sensor->status.framesize != requested_framesize", SOURCE)
        self.assertIn("active_framesize = s->status.framesize", SOURCE)
        self.assertIn("research_mode = active_framesize == FRAMESIZE_SVGA", SOURCE)
        self.assertIn("framesize = s->status.framesize", SOURCE)
        self.assertIn("s->status.framesize != requested_framesize", SOURCE)

    def test_framesize_change_flushes_stale_and_transition_frames(self):
        handler = SOURCE.split("static esp_err_t control_handler", 1)[1]
        handler = handler.split("static esp_err_t service_unavailable", 1)[0]
        setter = handler.index("s->set_framesize(s, requested_framesize)")
        flush = handler.index("camera_fb_t *stale = esp_camera_fb_get()", setter)
        publish = handler.index("active_framesize = s->status.framesize", flush)
        self.assertLess(setter, flush)
        self.assertLess(flush, publish)
        self.assertIn("for (int i = 0; i < 2; ++i)", handler)
        self.assertIn("esp_camera_fb_return(stale)", handler)
        self.assertIn("framesize_t previous_framesize = s->status.framesize", handler)
        self.assertIn("active_framesize = previous_framesize", handler)
        self.assertIn("recover_camera()", handler)

    def test_provisioning_reads_complete_body_and_decodes_form_values(self):
        self.assertIn("while (received < req->content_len)", SOURCE)
        self.assertIn("HTTPD_SOCK_ERR_TIMEOUT", SOURCE)
        self.assertIn("PROVISION_RECV_TIMEOUT_RETRIES", SOURCE)
        self.assertIn("form_decode(encoded_ssid", SOURCE)
        self.assertIn("form_decode(encoded_password", SOURCE)
        self.assertIn("ch == '+'", SOURCE)
        self.assertIn("ch == '%'", SOURCE)
        self.assertIn("src[i + 1] == '\\0' || src[i + 2] == '\\0'", SOURCE)

    def test_nvs_paths_are_fail_closed_and_handles_are_closed(self):
        lowered = SOURCE.lower()
        self.assertNotIn("nvs_flash_" + "erase", lowered)
        self.assertIn("nvs_ready = nvs == ESP_OK", SOURCE)
        self.assertIn("if (!nvs_ready)", SOURCE)
        self.assertIn("if (opened) nvs_close(nvs)", SOURCE)
        self.assertIn('error_json("persistent storage unavailable")', SOURCE)

    def test_wifi_disconnect_clears_truthful_state(self):
        handler = SOURCE.split("static void wifi_event", 1)[1]
        handler = handler.split("static bool read_wifi", 1)[0]
        self.assertIn("xEventGroupClearBits(wifi_events, WIFI_CONNECTED)", handler)
        self.assertIn('strcpy(current_ip, "0.0.0.0")', handler)
        self.assertIn("retry_count < MAX_WIFI_RETRIES", handler)

    def test_ov5640_upgrade_readiness_without_focus_side_effects(self):
        self.assertIn("OV5640_PID", SOURCE)
        lowered = SOURCE.lower()
        self.assertNotIn("autofocus", lowered)
        self.assertNotIn("set_focus", lowered)

    def test_bounded_recovery(self):
        self.assertRegex(SOURCE, r"MAX_WIFI_RETRIES\s+\d+")
        self.assertRegex(SOURCE, r"MAX_CAMERA_RECOVERIES\s+\d+")
        self.assertIn("frames_in_flight", SOURCE)
        self.assertIn("recovery deferred", SOURCE)
        self.assertIn("while (camera_recoveries < MAX_CAMERA_RECOVERIES && !camera_ready)", SOURCE)
        self.assertIn("camera_lock_invalidated = true", SOURCE)
        lock = SOURCE.split("static esp_err_t set_automatic", 1)[1]
        lock = lock.split("static esp_err_t auto_handler", 1)[0]
        self.assertNotIn("set_aec_value", lock)
        self.assertNotIn("set_agc_gain", lock)

    def test_exhausted_recovery_fails_closed_and_requires_fresh_lock(self):
        recovery = SOURCE.split("static bool recover_camera", 1)[1]
        recovery = recovery.split("static camera_fb_t *capture", 1)[0]
        unavailable = SOURCE.split("static void mark_camera_unavailable", 1)[1]
        unavailable = unavailable.split("static bool camera_init", 1)[0]
        self.assertGreaterEqual(recovery.count(
            'mark_camera_unavailable("recovery limit reached")'), 2)
        self.assertIn("camera_ready = false", unavailable)
        self.assertIn("camera_controls_locked = false", unavailable)
        self.assertIn("camera_lock_invalidated = true", unavailable)

    def test_manual_automatic_controls_recompute_lock_truthfully(self):
        handler = SOURCE.split("static esp_err_t control_handler", 1)[1]
        handler = handler.split("static esp_err_t service_unavailable", 1)[0]
        for control in ('"aec"', '"agc"', '"awb"', '"awb_gain"'):
            self.assertIn(control, handler)
        self.assertIn("s->set_awb_gain(s, effective)", handler)
        self.assertIn("camera_controls_locked = !camera_lock_invalidated && controls_are_locked(s)",
                      handler)
        helper = SOURCE.split("static bool controls_are_locked", 1)[1]
        helper = helper.split("static void mark_camera_unavailable", 1)[0]
        for state in ("status.aec", "status.agc", "status.awb", "status.awb_gain"):
            self.assertIn(state, helper)

    def test_diagnostics_are_snapshotted_under_camera_lock(self):
        handler = SOURCE.split("static esp_err_t status_handler", 1)[1]
        handler = handler.split("static esp_err_t set_automatic", 1)[0]
        unlock = handler.index("xSemaphoreGive(camera_lock)")
        self.assertLess(handler.index("captured = frames_captured"), unlock)
        self.assertLess(handler.index("stale_discarded = stale_frames_discarded"), unlock)
        self.assertIn('cJSON_AddNumberToObject(j, "stale_frames_discarded", stale_discarded)', handler)
        self.assertLess(handler.index("snprintf(camera_error"), unlock)
        self.assertIn('cJSON_AddStringToObject(j, "last_camera_error", camera_error)', handler)

    def test_dropped_frame_counter_is_atomic_across_http_cores(self):
        self.assertEqual(SOURCE.count(
            "__atomic_add_fetch(&frames_dropped, 1, __ATOMIC_RELAXED)"), 2)
        self.assertIn(
            "dropped = __atomic_load_n(&frames_dropped, __ATOMIC_RELAXED)", SOURCE)
        self.assertNotIn("frames_dropped++", SOURCE)

    def test_stream_advertisement_and_wifi_fallback_are_truthful(self):
        self.assertIn("stream_server_ready ? STREAM_PORT : CONTROL_PORT", SOURCE)
        self.assertIn("httpd_register_uri_handler(stream, &route) == ESP_OK", SOURCE)
        self.assertIn("init.nvs_enable = nvs_ready", SOURCE)
        self.assertIn("retry_count < MAX_WIFI_RETRIES", SOURCE)
        self.assertIn('xTaskCreateStatic(setup_ap_task, "setup_ap"', SOURCE)
        self.assertIn("esp_wifi_stop();\n    start_setup_ap();", SOURCE)

    def test_station_timeout_does_not_restart_an_active_setup_ap(self):
        start_wifi = SOURCE.split("static void start_wifi", 1)[1]
        start_wifi = start_wifi.split("void app_main", 1)[0]
        task = SOURCE.split("static void setup_ap_task", 1)[1]
        task = task.split("static void wifi_event", 1)[0]
        self.assertIn("SETUP_AP_TRANSITION_DONE", SOURCE)
        self.assertIn("xEventGroupSetBits(wifi_events, SETUP_AP_TRANSITION_DONE)", task)
        self.assertIn("__atomic_load_n(&ap_transition_pending", start_wifi)
        self.assertIn("xEventGroupWaitBits(wifi_events, SETUP_AP_TRANSITION_DONE", start_wifi)
        self.assertIn("if (!__atomic_load_n(&setup_ap, __ATOMIC_ACQUIRE))", start_wifi)
        self.assertIn("__atomic_compare_exchange_n(&ap_transition_pending", start_wifi)

    def test_worst_case_encoded_credentials_fit(self):
        self.assertIn("#define PROVISION_BODY_MAX 300", SOURCE)
        self.assertIn("char encoded_ssid[32 * 3 + 1]", SOURCE)
        self.assertIn("encoded_password[63 * 3 + 1]", SOURCE)

    def test_camera_is_initialized_before_network_discovery(self):
        main = SOURCE.split("void app_main(void)", 1)[1]
        self.assertLess(main.index("camera_ready = camera_init()"), main.index("start_wifi()"))
        self.assertIn("MAX_CAMERA_INIT_ATTEMPTS", main)
        self.assertNotIn("pdMS_TO_TICKS(5000)", main)

    def test_recovery_keeps_identity_truthful_but_requires_fresh_lock(self):
        status = SOURCE.split("static esp_err_t status_handler", 1)[1]
        status = status.split("static esp_err_t set_automatic", 1)[0]
        self.assertIn("initialized = camera_ready", status)
        self.assertIn("ready = initialized && !camera_lock_invalidated", status)
        self.assertIn('"camera_initialized", initialized', status)
        self.assertIn('"fresh_lock_required", camera_lock_invalidated', status)
        self.assertIn('initialized ? sensor_name(pid) : "unavailable"', status)

    def test_lock_controls_all_auto_exposure_and_white_balance_state(self):
        lock = SOURCE.split("static esp_err_t set_automatic", 1)[1]
        lock = lock.split("static esp_err_t auto_handler", 1)[0]
        self.assertIn("s->set_awb_gain(s, enabled)", lock)
        self.assertIn("s->status.awb_gain == enabled", lock)
        self.assertNotIn("set_aec_value", lock)
        self.assertNotIn("set_agc_gain", lock)

    def test_no_obvious_credentials_or_irreversible_security_calls(self):
        forbidden = ("esp_efuse", "secure_boot", "flash_encryption")
        lowered = SOURCE.lower()
        for item in forbidden:
            self.assertNotIn(item, lowered)
        self.assertIsNone(re.search(r'(?i)(wifi_ssid|wifi_password)\s*=\s*".+"', SOURCE))
        self.assertIsNone(re.search(r'(?i)ESP_LOG[A-Z]*\s*\([^;\n]*password', SOURCE))

    def test_bench_runs_full_parallel_acceptance_and_checks_zero_errors(self):
        self.assertIn("PARALLEL_HTTP_WORKERS = 6", BENCH)
        self.assertIn("max_workers=PARALLEL_HTTP_WORKERS", BENCH)
        self.assertIn("range(1, 21)", BENCH)
        self.assertIn("range(1, 11)", BENCH)
        self.assertIn("20/20 status and 10/10 valid JPEG captures", BENCH)
        self.assertIn('initial_error == "none" and final_error == "none"', BENCH)
        self.assertIn("initial_drops == 0 and final_drops == 0", BENCH)
        self.assertIn("ipaddress.ip_address(advertised)", BENCH)
        self.assertIn("advertised in expected", BENCH)
        self.assertIn("if stream_port == 80:", BENCH)
        self.assertIn("Advertised snapshot fallback", BENCH)
        self.assertNotIn('self.set_control("aec_value"', BENCH)
        self.assertNotIn('self.set_control("agc_gain"', BENCH)

    def test_workflow_builds_and_records_exact_head(self):
        self.assertIn("ref: ${{ env.CALCAM_SOURCE_SHA }}", WORKFLOW)
        safe_directory = 'git config --global --add safe.directory "$GITHUB_WORKSPACE"'
        exact_head = 'test "$(git rev-parse HEAD)" = "$CALCAM_SOURCE_SHA"'
        self.assertIn(safe_directory, WORKFLOW)
        self.assertLess(WORKFLOW.index(safe_directory), WORKFLOW.index(exact_head))
        self.assertIn(exact_head, WORKFLOW)
        self.assertIn('"$(git rev-parse HEAD)" > artifacts/BUILD_INFO.txt', WORKFLOW)


if __name__ == "__main__":
    unittest.main()
