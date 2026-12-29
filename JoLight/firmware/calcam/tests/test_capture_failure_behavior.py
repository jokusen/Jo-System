"""Execute the original firmware handlers against controlled camera/HTTP stubs.

Only SDK boundaries are simulated. No camera, Wi-Fi, or network access.
The C compiler checks the actual extracted firmware functions, not a second
implementation of their decision logic.
"""
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = (Path(__file__).parents[1] / "main" / "calcam.c").read_text()


def section(start, end):
    return SOURCE[SOURCE.index(start):SOURCE.index(end, SOURCE.index(start))]


STUBS = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <limits.h>
#include <sys/time.h>
#include <assert.h>

typedef int esp_err_t;
typedef int framesize_t;
enum {FRAMESIZE_VGA=1, FRAMESIZE_SVGA=2, ESP_OK=0};
#define QUALITY_MIN 0
#define QUALITY_MAX 63
#define AEC_VALUE_MIN 0
#define AEC_VALUE_MAX 1200
#define AGC_GAIN_MIN 0
#define AGC_GAIN_MAX 30
typedef struct {struct timeval timestamp;} camera_fb_t;
typedef struct {int unused;} httpd_req_t;
typedef struct {int unused;} cJSON;
typedef struct sensor sensor_t;
struct sensor {
    struct {int framesize, quality, aec, agc, awb, awb_gain, aec_value, agc_gain;} status;
    int (*set_framesize)(sensor_t*, int);
    int (*set_quality)(sensor_t*, int);
    int (*set_exposure_ctrl)(sensor_t*, int);
    int (*set_gain_ctrl)(sensor_t*, int);
    int (*set_whitebal)(sensor_t*, int);
    int (*set_awb_gain)(sensor_t*, int);
    int (*set_aec_value)(sensor_t*, int);
    int (*set_agc_gain)(sensor_t*, int);
};
static bool camera_ready=true, camera_controls_locked=true, camera_lock_invalidated=false;
static bool research_mode=false;
static framesize_t active_framesize=FRAMESIZE_VGA;
static uint32_t frames_captured,frames_in_flight,frames_dropped,capture_failures,stale_frames_discarded;
static char last_camera_error[48];
static int recoveries, returned, consumed, frame_count;
static camera_fb_t frames[3];
static int64_t clock_us=1000;
static int64_t esp_timer_get_time(void) {return clock_us;}
static camera_fb_t *esp_camera_fb_get(void) {
    return consumed < frame_count ? &frames[consumed++] : NULL;
}
static void esp_camera_fb_return(camera_fb_t *fb) {assert(fb); returned++;}
static bool take_camera_lock(void) {return true;}
static int camera_lock;
static void xSemaphoreGive(int unused) {(void)unused;}
static cJSON json_stub;
static cJSON *cJSON_CreateObject(void) {return &json_stub;}
static cJSON *error_json(const char *msg) {(void)msg;return &json_stub;}
static void cJSON_AddBoolToObject(cJSON *j,const char *k,bool v){(void)j;(void)k;(void)v;}
static void cJSON_AddNumberToObject(cJSON *j,const char *k,double v){(void)j;(void)k;(void)v;}
static void cJSON_AddStringToObject(cJSON *j,const char *k,const char *v){(void)j;(void)k;(void)v;}
static void cJSON_AddTrueToObject(cJSON *j,const char *k){(void)j;(void)k;}
static int send_json(httpd_req_t *req,cJSON *j,int status){(void)req;(void)j;return status;}
static int good_aec(sensor_t *s,int v){s->status.aec=v;return 0;}
static int good_agc(sensor_t *s,int v){s->status.agc=v;return 0;}
static int good_awb(sensor_t *s,int v){s->status.awb=v;return 0;}
static int good_awb_gain(sensor_t *s,int v){s->status.awb_gain=v;return 0;}
static int failed_set(sensor_t *s,int v){(void)s;(void)v;return -1;}
static int hardware_framesize=FRAMESIZE_VGA;
static int partial_framesize(sensor_t *s,int v) {
    /* SDK may write some registers, then restore only cached status. */
    (void)s;
    hardware_framesize=v;
    return -1;
}
static sensor_t sensor = {
    .status={.framesize=FRAMESIZE_VGA},
    .set_framesize=partial_framesize,.set_quality=failed_set,
    .set_exposure_ctrl=good_aec,.set_gain_ctrl=good_agc,
    .set_whitebal=good_awb,.set_awb_gain=good_awb_gain,
    .set_aec_value=failed_set,.set_agc_gain=failed_set,
};
static sensor_t *esp_camera_sensor_get(void){return &sensor;}
static bool recover_camera(void){
    recoveries++;
    hardware_framesize=active_framesize;
    sensor.status.framesize=active_framesize;
    if(camera_controls_locked) {
        camera_controls_locked=false;
        camera_lock_invalidated=true;
    }
    return true;
}
static int httpd_req_get_url_query_str(httpd_req_t *r,char *q,size_t n){
    (void)r;snprintf(q,n,"var=mode&val=research");return ESP_OK;
}
static int httpd_query_key_value(const char *q,const char *key,char *v,size_t n){
    (void)q;snprintf(v,n,"%s",strcmp(key,"var")==0?"mode":"research");return ESP_OK;
}
'''

SCENARIOS = r'''
static void time_frame(int index,long usec) {
    frames[index].timestamp.tv_sec=usec/1000000;
    frames[index].timestamp.tv_usec=usec%1000000;
}
int main(int argc,char **argv){
    assert(argc==2);
    httpd_req_t req={0};
    if (!strcmp(argv[1],"stale_then_fresh")) {
        frame_count=2;time_frame(0,100);time_frame(1,1001);
        assert(capture()==&frames[1]);
        assert(returned==1 && consumed==2 && frames_in_flight==1);
        assert(frames_captured==1 && recoveries==0 && capture_failures==0);
        assert(frames_dropped==0 && stale_frames_discarded==1);
    } else if (!strcmp(argv[1],"fresh_first")) {
        frame_count=1;time_frame(0,1001);
        assert(capture()==&frames[0]);
        assert(returned==0 && consumed==1 && frames_captured==1);
        assert(frames_dropped==0 && stale_frames_discarded==0);
    } else if (!strcmp(argv[1],"both_stale")) {
        frame_count=2;time_frame(0,100);time_frame(1,200);
        assert(capture()==NULL);
        assert(returned==2 && frames_in_flight==0 && frames_captured==0);
        assert(capture_failures==1 && recoveries==1);
        assert(frames_dropped==0 && stale_frames_discarded==2);
    } else if (!strcmp(argv[1],"partial_auto")) {
        sensor.set_gain_ctrl=failed_set;
        assert(set_automatic(&req,true)==503);
        assert(sensor.status.aec==1);
        assert(!camera_controls_locked && camera_lock_invalidated);
        sensor.set_gain_ctrl=good_agc;
        assert(set_automatic(&req,true)==200);
        assert(camera_lock_invalidated && !camera_controls_locked);
        assert(set_automatic(&req,false)==200);
        assert(!camera_lock_invalidated && camera_controls_locked);
    } else if (!strcmp(argv[1],"partial_framesize")) {
        assert(control_handler(&req)==400);
        assert(sensor.status.framesize==FRAMESIZE_VGA);
        assert(hardware_framesize==FRAMESIZE_VGA);
        assert(active_framesize==FRAMESIZE_VGA && !research_mode);
        assert(recoveries==1 && camera_lock_invalidated);
    } else return 2;
    return 0;
}
'''


class CaptureFailureBehavior(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        path = Path(cls.tmp.name)
        source = path / "harness.c"
        cls.binary = path / "harness"
        source.write_text(STUBS + "\n" +
            section("static bool controls_are_locked", "static bool camera_init") +
            section("static camera_fb_t *capture", "static void release_frame") +
            section("static esp_err_t set_automatic", "static esp_err_t auto_handler") +
            section("static bool parse_int_strict", "static esp_err_t service_unavailable") +
            SCENARIOS)
        result = subprocess.run(["cc", "-std=c11", "-O0", str(source), "-o", str(cls.binary)],
                                capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise RuntimeError(result.stderr)

    def verify_case(self, case):
        result = subprocess.run([str(self.binary),case],capture_output=True,text=True,timeout=5,
                                cwd=self.tmp.name)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_discards_stale_queued_frame(self):
        self.verify_case("stale_then_fresh")

    def test_does_not_discard_already_fresh_frame(self):
        self.verify_case("fresh_first")

    def test_bounded_stale_frames_fail_without_buffer_leak(self):
        self.verify_case("both_stale")

    def test_partial_auto_invalidates_lock_until_fresh_lock(self):
        self.verify_case("partial_auto")

    def test_failed_framesize_cached_status_cannot_skip_recovery(self):
        self.verify_case("partial_framesize")

if __name__ == "__main__":
    unittest.main()
