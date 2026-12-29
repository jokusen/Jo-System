#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <errno.h>
#include <limits.h>
#include <inttypes.h>
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "esp_camera.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_psram.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "lwip/sockets.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "cJSON.h"

#define FW_VERSION "0.1.0"
#define CONTROL_PORT 80
#define STREAM_PORT 81
#define DISCOVERY_PORT 38741
#define MAX_WIFI_RETRIES 8
#define MAX_CAMERA_RECOVERIES 3
#define MAX_CAMERA_INIT_ATTEMPTS 3
#define CAMERA_LOCK_MS 250
#define STREAM_FRAME_DELAY_MS 100
#define CONTROL_HTTP_PRIORITY 6
#define STREAM_HTTP_PRIORITY 4
#define CONTROL_HTTP_CORE 0
#define STREAM_HTTP_CORE 1
#define HTTP_STACK_SIZE 6144
#define CONTROL_MAX_OPEN_SOCKETS 7
#define PROVISION_RECV_TIMEOUT_RETRIES 2
#define PROVISION_BODY_MAX 300
#define QUALITY_MIN 0
#define QUALITY_MAX 63
#define AEC_VALUE_MIN 0
#define AEC_VALUE_MAX 1200
#define AGC_GAIN_MIN 0
#define AGC_GAIN_MAX 30
#define WIFI_CONNECTED BIT0
#define SETUP_AP_TRANSITION_DONE BIT1

static const char *TAG = "calcam";
static EventGroupHandle_t wifi_events;
static SemaphoreHandle_t camera_lock;
static bool camera_ready, research_mode, setup_ap, nvs_ready;
static bool camera_controls_locked, camera_lock_invalidated, stream_server_ready;
static framesize_t active_framesize = FRAMESIZE_VGA;
static uint32_t capture_failures, camera_recoveries, wifi_reconnects, frames_captured, frames_dropped;
static uint32_t frames_in_flight;
/* Intentionally discarded pre-request frames are not transport/error drops.
 * Accessed only under camera_lock by capture() and status_handler(). */
static uint32_t stale_frames_discarded;
static char last_camera_error[48] = "none";
static char current_ip[16] = "0.0.0.0";
static const char *boot_stage = "starting";
static int retry_count;
static bool ap_transition_pending;
static StaticTask_t setup_ap_task_buffer;
static StackType_t setup_ap_task_stack[3072];

static camera_config_t camera_config = {
    .pin_pwdn = -1, .pin_reset = -1, .pin_xclk = 10,
    .pin_sccb_sda = 40, .pin_sccb_scl = 39,
    .pin_d7 = 48, .pin_d6 = 11, .pin_d5 = 12, .pin_d4 = 14,
    .pin_d3 = 16, .pin_d2 = 18, .pin_d1 = 17, .pin_d0 = 15,
    .pin_vsync = 38, .pin_href = 47, .pin_pclk = 13,
    .xclk_freq_hz = 20000000, .ledc_timer = LEDC_TIMER_0,
    .ledc_channel = LEDC_CHANNEL_0, .pixel_format = PIXFORMAT_JPEG,
    /* Allocate for SVGA even though the sensor is switched to VGA after boot. */
    .frame_size = FRAMESIZE_SVGA, .jpeg_quality = 12, .fb_count = 1,
    .fb_location = CAMERA_FB_IN_PSRAM, .grab_mode = CAMERA_GRAB_WHEN_EMPTY,
};

static const char *sensor_name(uint16_t pid) {
    if (pid == OV3660_PID) return "OV3660";
    if (pid == OV2640_PID) return "OV2640";
    if (pid == OV5640_PID) return "OV5640";
    return "unknown";
}

static void framesize_dimensions(framesize_t framesize, int *width, int *height) {
    if (framesize == FRAMESIZE_SVGA) {
        *width = 800;
        *height = 600;
    } else {
        *width = 640;
        *height = 480;
    }
}

static bool take_camera_lock(void) {
    return camera_lock &&
           xSemaphoreTake(camera_lock, pdMS_TO_TICKS(CAMERA_LOCK_MS)) == pdTRUE;
}

static bool controls_are_locked(const sensor_t *sensor) {
    return sensor && !sensor->status.aec && !sensor->status.agc &&
           !sensor->status.awb && !sensor->status.awb_gain;
}

static void mark_camera_unavailable(const char *error) {
    camera_ready = false;
    camera_controls_locked = false;
    camera_lock_invalidated = true;
    snprintf(last_camera_error, sizeof(last_camera_error), "%s", error);
}

static bool camera_init(void) {
    if (!esp_psram_is_initialized()) {
        snprintf(last_camera_error, sizeof(last_camera_error), "PSRAM required");
        ESP_LOGE(TAG, "%s", last_camera_error);
        return false;
    }
    /*
     * esp32-camera sizes JPEG framebuffer storage from the initialization
     * frame size.  Always initialize for the largest selectable mode so a
     * later VGA -> SVGA control cannot overrun a VGA-sized allocation.  The
     * single-buffer WHEN_EMPTY mode is required for stable OV3660 capture on
     * the primary XIAO target. The driver can still queue one frame while idle;
     * capture() checks its start timestamp against each request.
     */
    framesize_t requested_framesize = active_framesize;
    camera_config.frame_size = FRAMESIZE_SVGA;
    esp_err_t err = esp_camera_init(&camera_config);
    if (err != ESP_OK) {
        snprintf(last_camera_error, sizeof(last_camera_error), "init: 0x%x", (unsigned)err);
        ESP_LOGE(TAG, "Camera initialization failed: %s", last_camera_error);
        return false;
    }
    sensor_t *sensor = esp_camera_sensor_get();
    if (!sensor) {
        snprintf(last_camera_error, sizeof(last_camera_error), "sensor unavailable");
        esp_camera_deinit();
        return false;
    }
    if (sensor->status.framesize != requested_framesize &&
        (sensor->set_framesize(sensor, requested_framesize) != 0 ||
         sensor->status.framesize != requested_framesize)) {
        snprintf(last_camera_error, sizeof(last_camera_error), "framesize rejected");
        ESP_LOGE(TAG, "Camera initialization failed: %s", last_camera_error);
        esp_camera_deinit();
        return false;
    }
    active_framesize = sensor->status.framesize;
    research_mode = active_framesize == FRAMESIZE_SVGA;
    ESP_LOGI(TAG, "Detected camera PID 0x%04x (%s)", sensor->id.PID, sensor_name(sensor->id.PID));
    snprintf(last_camera_error, sizeof(last_camera_error), "none");
    return true;
}

static bool recover_camera(void) {
    if (camera_recoveries >= MAX_CAMERA_RECOVERIES) {
        mark_camera_unavailable("recovery limit reached");
        return false;
    }
    if (__atomic_load_n(&frames_in_flight, __ATOMIC_RELAXED) != 0) {
        snprintf(last_camera_error, sizeof(last_camera_error), "recovery deferred");
        return false;
    }
    bool was_locked = camera_controls_locked;
    camera_ready = false;
    esp_camera_deinit();
    while (camera_recoveries < MAX_CAMERA_RECOVERIES && !camera_ready) {
        camera_recoveries++;
        vTaskDelay(pdMS_TO_TICKS(250));
        camera_ready = camera_init();
    }
    if (camera_ready && was_locked) {
        camera_controls_locked = false;
        camera_lock_invalidated = true;
        snprintf(last_camera_error, sizeof(last_camera_error), "lock invalidated by recovery");
    } else if (!camera_ready && camera_recoveries >= MAX_CAMERA_RECOVERIES) {
        mark_camera_unavailable("recovery limit reached");
    }
    return camera_ready;
}

static camera_fb_t *capture(void) {
    /* The pinned driver starts a frame on VSYNC as soon as the single buffer
     * is free, even without a waiting HTTP request. Its framebuffer timestamp
     * is the monotonic esp_timer_get_time() at frame start, not dequeue time.
     * Return at most one queued stale frame and accept only a fresh exposure. */
    const int64_t requested_at = esp_timer_get_time();
    for (int attempt = 0; attempt < 2; ++attempt) {
        camera_fb_t *fb = esp_camera_fb_get();
        if (!fb) break;
        const int64_t started_at = (int64_t)fb->timestamp.tv_sec * 1000000 +
                                   fb->timestamp.tv_usec;
        if (started_at >= requested_at) {
            frames_captured++;
            __atomic_add_fetch(&frames_in_flight, 1, __ATOMIC_RELAXED);
            return fb;
        }
        esp_camera_fb_return(fb);
        stale_frames_discarded++;
    }
    capture_failures++;
    snprintf(last_camera_error, sizeof(last_camera_error), "no fresh capture");
    recover_camera();
    return NULL;
}

static void release_frame(camera_fb_t *fb) {
    if (!fb) return;
    esp_camera_fb_return(fb);
    __atomic_sub_fetch(&frames_in_flight, 1, __ATOMIC_RELAXED);
}

/*
 * A camera framebuffer belongs to the single-buffer capture driver.  Never
 * lend it to TCP: a slow client could otherwise prevent every other handler
 * from acquiring a fresh frame for the full socket timeout.
 */
static uint8_t *copy_and_release_frame(camera_fb_t *fb, size_t *jpeg_len) {
    if (!fb || !jpeg_len) return NULL;
    *jpeg_len = fb->len;
    uint8_t *jpeg = heap_caps_malloc(*jpeg_len, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (jpeg) memcpy(jpeg, fb->buf, *jpeg_len);
    release_frame(fb);
    if (!jpeg) {
        __atomic_add_fetch(&frames_dropped, 1, __ATOMIC_RELAXED);
        snprintf(last_camera_error, sizeof(last_camera_error), "JPEG copy allocation failed");
    }
    return jpeg;
}

static esp_err_t send_json(httpd_req_t *req, cJSON *root, int status) {
    char *body = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    if (!body) return ESP_ERR_NO_MEM;
    httpd_resp_set_type(req, "application/json");
    if (status >= 400) {
        httpd_resp_set_status(req, status == 400 ? "400 Bad Request" : "503 Service Unavailable");
    }
    esp_err_t result = httpd_resp_send(req, body, HTTPD_RESP_USE_STRLEN);
    free(body);
    return result;
}

static cJSON *error_json(const char *message) {
    cJSON *j = cJSON_CreateObject();
    cJSON_AddFalseToObject(j, "ok");
    cJSON_AddStringToObject(j, "error", message);
    return j;
}

static esp_err_t status_handler(httpd_req_t *req) {
    bool initialized = false, ready = false;
    uint16_t pid = 0;
    framesize_t framesize = active_framesize;
    int quality = camera_config.jpeg_quality;
    int aec = 0, agc = 0, awb = 0, awb_gain = 0, aec_value = 0, agc_gain = 0;
    uint32_t captured = 0, failures = 0, recoveries = 0, reconnects = 0, dropped = 0;
    uint32_t stale_discarded = 0;
    char camera_error[sizeof(last_camera_error)];

    if (!take_camera_lock()) {
        return send_json(req, error_json("camera busy"), 503);
    }
    initialized = camera_ready;
    ready = initialized && !camera_lock_invalidated;
    if (initialized) {
        sensor_t *s = esp_camera_sensor_get();
        if (s) {
            pid = s->id.PID;
            framesize = s->status.framesize;
            quality = s->status.quality;
            aec = s->status.aec;
            agc = s->status.agc;
            awb = s->status.awb;
            awb_gain = s->status.awb_gain;
            aec_value = s->status.aec_value;
            agc_gain = s->status.agc_gain;
        } else {
            initialized = false;
            ready = false;
        }
    }
    captured = frames_captured;
    failures = capture_failures;
    recoveries = camera_recoveries;
    reconnects = wifi_reconnects;
    dropped = __atomic_load_n(&frames_dropped, __ATOMIC_RELAXED);
    stale_discarded = stale_frames_discarded;
    snprintf(camera_error, sizeof(camera_error), "%s", last_camera_error);
    xSemaphoreGive(camera_lock);

    int width = 0, height = 0;
    framesize_dimensions(framesize, &width, &height);
    cJSON *j = cJSON_CreateObject();
    cJSON_AddStringToObject(j, "protocol", "jolight-calcam-v1");
    cJSON_AddStringToObject(j, "name", "JoLight CalCam");
    cJSON_AddStringToObject(j, "model", "XIAO-ESP32S3-Sense");
    cJSON_AddStringToObject(j, "fw", FW_VERSION);
    cJSON_AddStringToObject(j, "boot_stage", boot_stage);
    cJSON_AddBoolToObject(j, "camera_ready", ready);
    cJSON_AddBoolToObject(j, "camera_initialized", initialized);
    cJSON_AddBoolToObject(j, "fresh_lock_required", camera_lock_invalidated);
    cJSON_AddBoolToObject(j, "controls_locked", camera_controls_locked);
    cJSON_AddNumberToObject(j, "sensor_pid", pid);
    cJSON_AddStringToObject(j, "sensor_name", initialized ? sensor_name(pid) : "unavailable");
    cJSON_AddStringToObject(j, "mode", framesize == FRAMESIZE_SVGA ? "research" : "preview");
    cJSON_AddNumberToObject(j, "width", width);
    cJSON_AddNumberToObject(j, "height", height);
    cJSON_AddNumberToObject(j, "jpeg_quality", quality);
    cJSON_AddNumberToObject(j, "stream_port", stream_server_ready ? STREAM_PORT : CONTROL_PORT);
    cJSON_AddNumberToObject(j, "aec", aec);
    cJSON_AddNumberToObject(j, "agc", agc);
    cJSON_AddNumberToObject(j, "awb", awb);
    cJSON_AddNumberToObject(j, "awb_gain", awb_gain);
    cJSON_AddNumberToObject(j, "aec_value", aec_value);
    cJSON_AddNumberToObject(j, "exposure", aec_value);
    cJSON_AddNumberToObject(j, "agc_gain", agc_gain);
    cJSON_AddNumberToObject(j, "gain", agc_gain);
    cJSON_AddNumberToObject(j, "uptime_ms", esp_timer_get_time() / 1000);
    wifi_ap_record_t ap;
    bool setup_ap_active = __atomic_load_n(&setup_ap, __ATOMIC_ACQUIRE);
    int rssi = (!setup_ap_active && esp_wifi_sta_get_ap_info(&ap) == ESP_OK) ? ap.rssi : 0;
    cJSON_AddNumberToObject(j, "wifi_rssi", rssi);
    cJSON_AddNumberToObject(j, "free_heap", esp_get_free_heap_size());
    cJSON_AddNumberToObject(j, "free_psram", heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    cJSON_AddNumberToObject(j, "frames_captured", captured);
    cJSON_AddNumberToObject(j, "capture_failures", failures);
    cJSON_AddNumberToObject(j, "camera_recoveries", recoveries);
    cJSON_AddNumberToObject(j, "wifi_reconnects", reconnects);
    cJSON_AddNumberToObject(j, "frames_dropped", dropped);
    cJSON_AddNumberToObject(j, "stale_frames_discarded", stale_discarded);
    cJSON_AddNumberToObject(j, "reset_reason", esp_reset_reason());
    cJSON_AddStringToObject(j, "last_camera_error", camera_error);
    cJSON_AddBoolToObject(j, "setup_ap", setup_ap_active);
    cJSON_AddBoolToObject(j, "nvs_ready", nvs_ready);
    return send_json(req, j, 200);
}

static esp_err_t set_automatic(httpd_req_t *req, bool enabled) {
    if (!take_camera_lock()) {
        return send_json(req, error_json("camera busy"), 503);
    }
    if (!camera_ready) {
        xSemaphoreGive(camera_lock);
        return send_json(req, error_json("camera unavailable"), 503);
    }
    sensor_t *s = esp_camera_sensor_get();
    if (!s) {
        xSemaphoreGive(camera_lock);
        return send_json(req, error_json("sensor unavailable"), 503);
    }

    int rc = s->set_exposure_ctrl(s, enabled) |
             s->set_gain_ctrl(s, enabled) |
             s->set_whitebal(s, enabled) |
             s->set_awb_gain(s, enabled);
    bool actual = s->status.aec == enabled &&
                  s->status.agc == enabled &&
                  s->status.awb == enabled &&
                  s->status.awb_gain == enabled;

    cJSON *j = cJSON_CreateObject();
    cJSON_AddBoolToObject(j, "ok", rc == 0 && actual);
    cJSON_AddNumberToObject(j, "aec", s->status.aec);
    cJSON_AddNumberToObject(j, "agc", s->status.agc);
    cJSON_AddNumberToObject(j, "awb", s->status.awb);
    cJSON_AddNumberToObject(j, "awb_gain", s->status.awb_gain);
    cJSON_AddNumberToObject(j, "aec_value", s->status.aec_value);
    cJSON_AddNumberToObject(j, "exposure", s->status.aec_value);
    cJSON_AddNumberToObject(j, "agc_gain", s->status.agc_gain);
    cJSON_AddNumberToObject(j, "gain", s->status.agc_gain);
    if (rc || !actual) {
        cJSON_AddStringToObject(j, "error", "sensor did not apply requested automatic state");
    }
    if (!enabled && rc == 0 && actual) {
        camera_controls_locked = true;
        camera_lock_invalidated = false;
        snprintf(last_camera_error, sizeof(last_camera_error), "none");
    } else if (enabled && rc == 0 && actual) {
        camera_controls_locked = false;
    } else {
        /* Some SDK setters may have changed registers before another fails.
         * Neither the old LOCK nor cached automatic status proves safety. */
        camera_controls_locked = false;
        camera_lock_invalidated = true;
        snprintf(last_camera_error, sizeof(last_camera_error), "automatic state unverified");
    }
    xSemaphoreGive(camera_lock);
    return send_json(req, j, (rc == 0 && actual) ? 200 : 503);
}

static esp_err_t auto_handler(httpd_req_t *req) { return set_automatic(req, true); }
static esp_err_t lock_handler(httpd_req_t *req) { return set_automatic(req, false); }

static bool parse_int_strict(const char *text, int *value) {
    if (!text || !*text) return false;
    errno = 0;
    char *end = NULL;
    long parsed = strtol(text, &end, 10);
    if (errno == ERANGE || end == text || *end != '\0' ||
        parsed < INT_MIN || parsed > INT_MAX) {
        return false;
    }
    *value = (int)parsed;
    return true;
}

static bool in_range(int value, int minimum, int maximum) {
    return value >= minimum && value <= maximum;
}

static esp_err_t control_handler(httpd_req_t *req) {
    char query[128], var[24], val[24];
    if (httpd_req_get_url_query_str(req, query, sizeof(query)) != ESP_OK ||
        httpd_query_key_value(query, "var", var, sizeof(var)) != ESP_OK ||
        httpd_query_key_value(query, "val", val, sizeof(val)) != ESP_OK) {
        return send_json(req, error_json("var and val are required"), 400);
    }

    if (!take_camera_lock()) {
        return send_json(req, error_json("camera busy"), 503);
    }
    if (!camera_ready || camera_lock_invalidated) {
        xSemaphoreGive(camera_lock);
        return send_json(req, error_json("camera unavailable"), 503);
    }
    sensor_t *s = esp_camera_sensor_get();
    if (!s) {
        xSemaphoreGive(camera_lock);
        return send_json(req, error_json("sensor unavailable"), 503);
    }

    int rc = -1;
    int effective = 0;
    int reported_value = 0;
    bool numeric = false;
    bool valid_request = false;
    framesize_t requested_framesize = active_framesize;
    bool framesize_request = false;

    if (!strcmp(var, "mode")) {
        if (!strcmp(val, "research")) {
            requested_framesize = FRAMESIZE_SVGA;
            framesize_request = true;
        } else if (!strcmp(val, "preview")) {
            requested_framesize = FRAMESIZE_VGA;
            framesize_request = true;
        }
    } else if (!strcmp(var, "framesize")) {
        if (!strcmp(val, "SVGA")) {
            requested_framesize = FRAMESIZE_SVGA;
            framesize_request = true;
        } else if (!strcmp(val, "VGA")) {
            requested_framesize = FRAMESIZE_VGA;
            framesize_request = true;
        }
    } else {
        numeric = parse_int_strict(val, &effective);
        if (numeric) {
            if (!strcmp(var, "quality") && in_range(effective, QUALITY_MIN, QUALITY_MAX)) {
                valid_request = true;
                rc = s->set_quality(s, effective);
                reported_value = s->status.quality;
            } else if (!strcmp(var, "aec") && in_range(effective, 0, 1)) {
                valid_request = true;
                rc = s->set_exposure_ctrl(s, effective);
                reported_value = s->status.aec;
            } else if (!strcmp(var, "agc") && in_range(effective, 0, 1)) {
                valid_request = true;
                rc = s->set_gain_ctrl(s, effective);
                reported_value = s->status.agc;
            } else if (!strcmp(var, "awb") && in_range(effective, 0, 1)) {
                valid_request = true;
                rc = s->set_whitebal(s, effective);
                reported_value = s->status.awb;
            } else if (!strcmp(var, "awb_gain") && in_range(effective, 0, 1)) {
                valid_request = true;
                rc = s->set_awb_gain(s, effective);
                reported_value = s->status.awb_gain;
            } else if ((!strcmp(var, "aec_value") || !strcmp(var, "exposure")) &&
                       in_range(effective, AEC_VALUE_MIN, AEC_VALUE_MAX)) {
                valid_request = true;
                rc = s->set_aec_value(s, effective);
                reported_value = s->status.aec_value;
            } else if ((!strcmp(var, "agc_gain") || !strcmp(var, "gain")) &&
                       in_range(effective, AGC_GAIN_MIN, AGC_GAIN_MAX)) {
                valid_request = true;
                rc = s->set_agc_gain(s, effective);
                reported_value = s->status.agc_gain;
            }
            if (valid_request && rc == 0 && reported_value != effective) {
                rc = -1;
            }
            if (valid_request && rc == 0 &&
                (!strcmp(var, "aec") || !strcmp(var, "agc") ||
                 !strcmp(var, "awb") || !strcmp(var, "awb_gain"))) {
                camera_controls_locked = !camera_lock_invalidated && controls_are_locked(s);
            }
        }
    }

    if (framesize_request) {
        framesize_t previous_framesize = s->status.framesize;
        valid_request = true;
        rc = s->set_framesize(s, requested_framesize);
        if (rc == 0 && s->status.framesize != requested_framesize) rc = -1;
        if (rc == 0) {
            /* Discard both a queued old frame and the transition frame. */
            for (int i = 0; i < 2; ++i) {
                camera_fb_t *stale = esp_camera_fb_get();
                if (!stale) { rc = -1; break; }
                esp_camera_fb_return(stale);
            }
        }
        if (rc != 0) {
            /* The OV3660 driver can restore only its cached framesize after
             * partially writing registers. Reinitialize to the previous
             * accepted size on any setter or post-change flush failure. */
            active_framesize = previous_framesize;
            research_mode = active_framesize == FRAMESIZE_SVGA;
            if (!recover_camera()) {
                mark_camera_unavailable("framesize recovery failed");
            }
        }
        if (rc == 0) {
            active_framesize = s->status.framesize;
            research_mode = active_framesize == FRAMESIZE_SVGA;
        }
    }

    cJSON *j = rc ? error_json(valid_request ?
                               "unsupported or rejected control" :
                               "unknown, malformed, or out-of-range control") :
                         cJSON_CreateObject();
    if (!rc) {
        cJSON_AddTrueToObject(j, "ok");
        cJSON_AddStringToObject(j, "var", var);
        if (numeric) cJSON_AddNumberToObject(j, "value", reported_value);
        else cJSON_AddStringToObject(j, "value", val);
        cJSON_AddNumberToObject(j, "aec_value", s->status.aec_value);
        cJSON_AddNumberToObject(j, "exposure", s->status.aec_value);
        cJSON_AddNumberToObject(j, "agc_gain", s->status.agc_gain);
        cJSON_AddNumberToObject(j, "gain", s->status.agc_gain);
    }
    xSemaphoreGive(camera_lock);
    return send_json(req, j, rc ? 400 : 200);
}

static esp_err_t service_unavailable(httpd_req_t *req, const char *message) {
    httpd_resp_set_status(req, "503 Service Unavailable");
    httpd_resp_set_type(req, "text/plain");
    return httpd_resp_sendstr(req, message);
}

static esp_err_t capture_handler(httpd_req_t *req) {
    if (!take_camera_lock()) {
        return service_unavailable(req, "camera busy");
    }
    if (!camera_ready || camera_lock_invalidated) {
        xSemaphoreGive(camera_lock);
        return service_unavailable(req, "camera unavailable");
    }
    camera_fb_t *fb = capture();
    size_t jpeg_len = 0;
    uint8_t *jpeg = copy_and_release_frame(fb, &jpeg_len);
    xSemaphoreGive(camera_lock);
    if (!jpeg) {
        return service_unavailable(req, "capture failed");
    }

    httpd_resp_set_type(req, "image/jpeg");
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    esp_err_t rc = httpd_resp_send(req, (const char *)jpeg, jpeg_len);
    free(jpeg);
    return rc;
}

static esp_err_t stream_handler(httpd_req_t *req) {
    static const char *content_type = "multipart/x-mixed-replace;boundary=frame";
    static const char *boundary = "\r\n--frame\r\n";
    static const char *part_header = "Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n";
    esp_err_t rc = httpd_resp_set_type(req, content_type);
    if (rc != ESP_OK) return rc;
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");

    while (1) {
        if (!take_camera_lock()) {
            __atomic_add_fetch(&frames_dropped, 1, __ATOMIC_RELAXED);
            vTaskDelay(pdMS_TO_TICKS(STREAM_FRAME_DELAY_MS));
            continue;
        }
        if (!camera_ready || camera_lock_invalidated) {
            xSemaphoreGive(camera_lock);
            break;
        }
        camera_fb_t *fb = capture();
        size_t jpeg_len = 0;
        uint8_t *jpeg = copy_and_release_frame(fb, &jpeg_len);
        xSemaphoreGive(camera_lock);
        if (!jpeg) {
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }

        char head[64];
        int n = snprintf(head, sizeof(head), part_header, (unsigned)jpeg_len);
        rc = httpd_resp_send_chunk(req, boundary, HTTPD_RESP_USE_STRLEN);
        if (rc == ESP_OK) rc = httpd_resp_send_chunk(req, head, n);
        if (rc == ESP_OK) rc = httpd_resp_send_chunk(req, (char *)jpeg, jpeg_len);
        free(jpeg);
        if (rc != ESP_OK) {
            ESP_LOGI(TAG, "MJPEG client disconnected: %s", esp_err_to_name(rc));
            return rc;
        }
        vTaskDelay(pdMS_TO_TICKS(STREAM_FRAME_DELAY_MS));
    }
    return httpd_resp_send_chunk(req, NULL, 0);
}

static bool valid_credential(const char *s, size_t max) {
    size_t n = strnlen(s, max);
    return n > 0 && n < max;
}

static int hex_value(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static bool form_decode(const char *src, char *dst, size_t dst_len) {
    size_t out = 0;
    for (size_t i = 0; src[i]; i++) {
        unsigned char ch = (unsigned char)src[i];
        if (ch == '+') {
            ch = ' ';
        } else if (ch == '%') {
            if (src[i + 1] == '\0' || src[i + 2] == '\0') return false;
            int hi = hex_value(src[i + 1]);
            int lo = hex_value(src[i + 2]);
            if (hi < 0 || lo < 0) return false;
            ch = (unsigned char)((hi << 4) | lo);
            if (ch == 0) return false;
            i += 2;
        }
        if (out + 1 >= dst_len) return false;
        dst[out++] = (char)ch;
    }
    dst[out] = '\0';
    return true;
}

static esp_err_t provision_handler(httpd_req_t *req) {
    if (!__atomic_load_n(&setup_ap, __ATOMIC_ACQUIRE) ||
        req->content_len < 1 || req->content_len > PROVISION_BODY_MAX) {
        return send_json(req, error_json("provisioning unavailable or invalid length"), 400);
    }
    if (!nvs_ready) {
        return send_json(req, error_json("persistent storage unavailable"), 503);
    }

    char body[PROVISION_BODY_MAX + 1] = {0};
    size_t received = 0;
    int timeout_retries = 0;
    while (received < req->content_len) {
        int got = httpd_req_recv(req, body + received, req->content_len - received);
        if (got == HTTPD_SOCK_ERR_TIMEOUT) {
            if (++timeout_retries > PROVISION_RECV_TIMEOUT_RETRIES) {
                memset(body, 0, sizeof(body));
                return send_json(req, error_json("provisioning receive timeout"), 400);
            }
            continue;
        }
        if (got <= 0) {
            memset(body, 0, sizeof(body));
            return send_json(req, error_json("incomplete provisioning body"), 400);
        }
        received += (size_t)got;
    }
    body[received] = '\0';

    char encoded_ssid[32 * 3 + 1] = {0}, encoded_password[63 * 3 + 1] = {0};
    char ssid[33] = {0}, password[65] = {0};
    bool parsed =
        httpd_query_key_value(body, "ssid", encoded_ssid, sizeof(encoded_ssid)) == ESP_OK &&
        httpd_query_key_value(body, "password", encoded_password, sizeof(encoded_password)) == ESP_OK &&
        form_decode(encoded_ssid, ssid, sizeof(ssid)) &&
        form_decode(encoded_password, password, sizeof(password)) &&
        valid_credential(ssid, sizeof(ssid)) &&
        strlen(password) >= 8 && strlen(password) <= 63;
    if (!parsed) {
        memset(password, 0, sizeof(password));
        memset(encoded_password, 0, sizeof(encoded_password));
        memset(body, 0, sizeof(body));
        return send_json(req, error_json("valid URL-encoded ssid and password (8-63 chars) required"), 400);
    }

    nvs_handle_t nvs;
    bool opened = false;
    esp_err_t rc = nvs_open("wifi", NVS_READWRITE, &nvs);
    if (rc == ESP_OK) {
        opened = true;
        rc = nvs_set_str(nvs, "ssid", ssid);
    }
    if (rc == ESP_OK) rc = nvs_set_str(nvs, "password", password);
    if (rc == ESP_OK) rc = nvs_commit(nvs);
    if (opened) nvs_close(nvs);

    memset(password, 0, sizeof(password));
    memset(encoded_password, 0, sizeof(encoded_password));
    memset(body, 0, sizeof(body));
    if (rc != ESP_OK) {
        return send_json(req, error_json("NVS write failed"), 503);
    }

    cJSON *j = cJSON_CreateObject();
    cJSON_AddTrueToObject(j, "ok");
    cJSON_AddStringToObject(j, "next", "restart device to connect");
    return send_json(req, j, 200);
}

static void start_servers(void) {
    httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
    cfg.server_port = CONTROL_PORT;
    cfg.task_priority = CONTROL_HTTP_PRIORITY;
    cfg.stack_size = HTTP_STACK_SIZE;
    cfg.core_id = CONTROL_HTTP_CORE;
    cfg.max_uri_handlers = 8;
    /* Seven admitted clients match the bounded six-way acceptance load with
     * one spare control connection; unlike LRU purging, active requests are
     * never intentionally evicted to fake higher concurrency. */
    cfg.max_open_sockets = CONTROL_MAX_OPEN_SOCKETS;
    cfg.lru_purge_enable = false;
    cfg.recv_wait_timeout = 5;
    cfg.send_wait_timeout = 5;
    httpd_handle_t ctl = NULL;
    if (httpd_start(&ctl, &cfg) == ESP_OK) {
        httpd_uri_t routes[] = {
            {"/api/v1/status", HTTP_GET, status_handler, NULL},
            {"/api/v1/control", HTTP_GET, control_handler, NULL},
            {"/api/v1/calbox/auto", HTTP_POST, auto_handler, NULL},
            {"/api/v1/calbox/lock", HTTP_POST, lock_handler, NULL},
            {"/capture.jpg", HTTP_GET, capture_handler, NULL},
            {"/api/v1/wifi", HTTP_POST, provision_handler, NULL}
        };
        for (size_t i = 0; i < sizeof(routes) / sizeof(routes[0]); i++) {
            httpd_register_uri_handler(ctl, &routes[i]);
        }
    }

    cfg.server_port = STREAM_PORT;
    cfg.ctrl_port = 32769;
    cfg.task_priority = STREAM_HTTP_PRIORITY;
    cfg.core_id = STREAM_HTTP_CORE;
    cfg.max_uri_handlers = 1;
    cfg.max_open_sockets = 1;
    cfg.backlog_conn = 1;
    cfg.send_wait_timeout = 2;
    httpd_handle_t stream = NULL;
    if (httpd_start(&stream, &cfg) == ESP_OK) {
        httpd_uri_t route = {"/stream", HTTP_GET, stream_handler, NULL};
        if (httpd_register_uri_handler(stream, &route) == ESP_OK) {
            stream_server_ready = true;
        } else {
            httpd_stop(stream);
        }
    }
}

static void discovery_task(void *arg) {
    int fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
    if (fd < 0) {
        ESP_LOGE(TAG, "Discovery socket creation failed");
        vTaskDelete(NULL);
        return;
    }
    struct sockaddr_in addr = {
        .sin_family = AF_INET,
        .sin_port = htons(DISCOVERY_PORT),
        .sin_addr.s_addr = htonl(INADDR_ANY)
    };
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        ESP_LOGE(TAG, "Discovery bind failed");
        close(fd);
        vTaskDelete(NULL);
        return;
    }

    char buf[64];
    while (1) {
        struct sockaddr_in peer;
        socklen_t len = sizeof(peer);
        int n = recvfrom(fd, buf, sizeof(buf) - 1, 0, (struct sockaddr *)&peer, &len);
        if (n < 0) continue;
        buf[n] = 0;
        if (!strcmp(buf, "JOLIGHT_CALCAM_DISCOVER_V1")) {
            char out[192];
            snprintf(out, sizeof(out),
                     "{\"protocol\":\"jolight-calcam-v1\",\"name\":\"JoLight CalCam\","
                     "\"model\":\"XIAO-ESP32S3-Sense\",\"fw\":\"%s\",\"ip\":\"%s\"}",
                     FW_VERSION, current_ip);
            sendto(fd, out, strlen(out), 0, (struct sockaddr *)&peer, len);
        }
    }
}

static void start_setup_ap(void);

static void setup_ap_task(void *arg) {
    esp_wifi_stop();
    start_setup_ap();
    __atomic_store_n(&ap_transition_pending, false, __ATOMIC_RELEASE);
    xEventGroupSetBits(wifi_events, SETUP_AP_TRANSITION_DONE);
    vTaskDelete(NULL);
}

static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data) {
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupClearBits(wifi_events, WIFI_CONNECTED);
        strcpy(current_ip, "0.0.0.0");
        if (!__atomic_load_n(&setup_ap, __ATOMIC_ACQUIRE) &&
            retry_count < MAX_WIFI_RETRIES) {
            retry_count++;
            wifi_reconnects++;
            esp_wifi_connect();
        } else if (!__atomic_load_n(&setup_ap, __ATOMIC_ACQUIRE)) {
            bool expected = false;
            if (!__atomic_compare_exchange_n(&ap_transition_pending, &expected, true,
                                             false, __ATOMIC_ACQ_REL,
                                             __ATOMIC_ACQUIRE)) {
                return;
            }
            xEventGroupClearBits(wifi_events, SETUP_AP_TRANSITION_DONE);
            if (!xTaskCreateStatic(setup_ap_task, "setup_ap", 3072, NULL, 5,
                                   setup_ap_task_stack, &setup_ap_task_buffer)) {
                __atomic_store_n(&ap_transition_pending, false, __ATOMIC_RELEASE);
                xEventGroupSetBits(wifi_events, SETUP_AP_TRANSITION_DONE);
                ESP_LOGE(TAG, "Setup AP transition task allocation failed");
            }
        }
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *event = data;
        snprintf(current_ip, sizeof(current_ip), IPSTR, IP2STR(&event->ip_info.ip));
        retry_count = 0;
        xEventGroupSetBits(wifi_events, WIFI_CONNECTED);
    }
}

static bool read_wifi(char *ssid, size_t ssid_len, char *password, size_t pass_len) {
    if (!nvs_ready) return false;
    nvs_handle_t nvs;
    if (nvs_open("wifi", NVS_READONLY, &nvs) != ESP_OK) return false;
    esp_err_t a = nvs_get_str(nvs, "ssid", ssid, &ssid_len);
    esp_err_t b = nvs_get_str(nvs, "password", password, &pass_len);
    nvs_close(nvs);
    return a == ESP_OK && b == ESP_OK &&
           valid_credential(ssid, ssid_len) &&
           strlen(password) >= 8 && strlen(password) <= 63;
}

static void start_setup_ap(void) {
    uint8_t mac[6];
    esp_read_mac(mac, ESP_MAC_WIFI_SOFTAP);
    wifi_config_t ap = {0};
    snprintf((char *)ap.ap.ssid, sizeof(ap.ap.ssid),
             "JoLight-CalCam-%02X%02X", mac[4], mac[5]);
    ap.ap.ssid_len = strlen((char *)ap.ap.ssid);
    ap.ap.channel = 1;
    ap.ap.max_connection = 2;
    ap.ap.authmode = WIFI_AUTH_OPEN;
    if (esp_wifi_set_mode(WIFI_MODE_AP) != ESP_OK ||
        esp_wifi_set_config(WIFI_IF_AP, &ap) != ESP_OK ||
        esp_wifi_start() != ESP_OK) {
        ESP_LOGE(TAG, "Setup AP start failed");
        strcpy(current_ip, "0.0.0.0");
        return;
    }
    strcpy(current_ip, "192.168.4.1");
    __atomic_store_n(&setup_ap, true, __ATOMIC_RELEASE);
    ESP_LOGW(TAG, "Setup AP %s (open, temporary); provision locally via /api/v1/wifi",
             ap.ap.ssid);
}

static void start_wifi(void) {
    wifi_events = xEventGroupCreate();
    if (!wifi_events || esp_netif_init() != ESP_OK ||
        esp_event_loop_create_default() != ESP_OK ||
        !esp_netif_create_default_wifi_sta() ||
        !esp_netif_create_default_wifi_ap()) {
        ESP_LOGE(TAG, "Wi-Fi infrastructure initialization failed");
        return;
    }
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    init.nvs_enable = nvs_ready;
    if (esp_wifi_init(&init) != ESP_OK) {
        ESP_LOGE(TAG, "Wi-Fi initialization failed");
        return;
    }
    if (esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event, NULL) != ESP_OK ||
        esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL) != ESP_OK) {
        ESP_LOGE(TAG, "Wi-Fi event registration failed");
        return;
    }

    char ssid[33] = {0}, password[65] = {0};
    if (!read_wifi(ssid, sizeof(ssid), password, sizeof(password))) {
        memset(password, 0, sizeof(password));
        start_setup_ap();
        return;
    }

    wifi_config_t sta = {0};
    size_t ssid_len = strlen(ssid);
    size_t password_len = strlen(password);
    memcpy(sta.sta.ssid, ssid, ssid_len);
    memcpy(sta.sta.password, password, password_len);
    sta.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
    memset(password, 0, sizeof(password));
    if (esp_wifi_set_mode(WIFI_MODE_STA) != ESP_OK ||
        esp_wifi_set_config(WIFI_IF_STA, &sta) != ESP_OK ||
        esp_wifi_start() != ESP_OK || esp_wifi_connect() != ESP_OK) {
        ESP_LOGE(TAG, "Station start failed; falling back to setup AP");
        esp_wifi_stop();
        start_setup_ap();
        return;
    }

    EventBits_t bits = xEventGroupWaitBits(
        wifi_events, WIFI_CONNECTED, pdFALSE, pdFALSE, pdMS_TO_TICKS(20000));
    if (!(bits & WIFI_CONNECTED)) {
        if (__atomic_load_n(&ap_transition_pending, __ATOMIC_ACQUIRE)) {
            xEventGroupWaitBits(wifi_events, SETUP_AP_TRANSITION_DONE,
                                pdFALSE, pdFALSE, pdMS_TO_TICKS(5000));
        }
        if (!__atomic_load_n(&setup_ap, __ATOMIC_ACQUIRE)) {
            bool expected = false;
            if (__atomic_compare_exchange_n(&ap_transition_pending, &expected, true,
                                            false, __ATOMIC_ACQ_REL,
                                            __ATOMIC_ACQUIRE)) {
                xEventGroupClearBits(wifi_events, SETUP_AP_TRANSITION_DONE);
                esp_wifi_stop();
                start_setup_ap();
                __atomic_store_n(&ap_transition_pending, false, __ATOMIC_RELEASE);
                xEventGroupSetBits(wifi_events, SETUP_AP_TRANSITION_DONE);
            }
        }
    }
}

void app_main(void) {
    esp_err_t nvs = nvs_flash_init();
    nvs_ready = nvs == ESP_OK;
    if (!nvs_ready) {
        ESP_LOGW(TAG, "NVS unavailable (0x%x); persistent Wi-Fi changes disabled",
                 (unsigned)nvs);
    }

    camera_lock = xSemaphoreCreateMutex();
    if (!camera_lock) {
        ESP_LOGE(TAG, "Camera mutex allocation failed");
        boot_stage = "camera_unavailable";
    }

    boot_stage = "camera_initializing";
    if (camera_lock && take_camera_lock()) {
        for (int attempt = 1; attempt <= MAX_CAMERA_INIT_ATTEMPTS && !camera_ready; ++attempt) {
            camera_ready = camera_init();
            if (!camera_ready && attempt < MAX_CAMERA_INIT_ATTEMPTS) {
                ESP_LOGW(TAG, "Camera init attempt %d/%d failed; retrying", attempt,
                         MAX_CAMERA_INIT_ATTEMPTS);
                vTaskDelay(pdMS_TO_TICKS(250));
            }
        }
        xSemaphoreGive(camera_lock);
    }
    boot_stage = camera_ready ? "network_starting" : "camera_unavailable";
    start_wifi();
    boot_stage = camera_ready ? "ready" : "camera_unavailable";
    start_servers();
    xTaskCreate(discovery_task, "discovery", 4096, NULL, 4, NULL);
    ESP_LOGI(TAG, "JoLight CalCam %s at %s; camera=%s", FW_VERSION, current_ip,
             camera_ready ? "ready" : "unavailable");
}
