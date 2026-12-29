#include <WiFi.h>
#include <WiFiUdp.h>
#include <ESPmDNS.h>
#include "esp_camera.h"
#include "esp_http_server.h"
#include "img_converters.h"
#include "wifi_config.h"

// Seeed Studio XIAO ESP32-S3 Sense official camera pinout (OV3660/OV2640/OV5640 compatible).
#define CAM_XCLK 10
#define CAM_PCLK 13
#define CAM_VSYNC 38
#define CAM_HREF 47
#define CAM_D0 15
#define CAM_D1 17
#define CAM_D2 18
#define CAM_D3 16
#define CAM_D4 14
#define CAM_D5 12
#define CAM_D6 11
#define CAM_D7 48
#define CAM_SIOD 40
#define CAM_SIOC 39

static const uint16_t DISCOVERY_PORT=38741;
static const char *FW_VERSION="0.2.2";
WiFiUDP udp;
httpd_handle_t control_httpd=NULL;
httpd_handle_t stream_httpd=NULL;
bool measurement_locked=false;

static esp_err_t send_json(httpd_req_t *req,const String &s){
  httpd_resp_set_type(req,"application/json");
  httpd_resp_set_hdr(req,"Access-Control-Allow-Origin","*");
  return httpd_resp_send(req,s.c_str(),s.length());
}

static String status_json(){
  sensor_t *s=esp_camera_sensor_get();
  String j="{\"protocol\":\"jolight-calcam-v1\",\"name\":\"";
  j+=CALCAM_NAME; j+="\",\"model\":\"XIAO-ESP32S3-Sense-OV3660\",\"fw\":\"";
  j+=FW_VERSION; j+="\",\"ip\":\""; j+=WiFi.localIP().toString(); j+="\"";
  j+=",\"stream_port\":"; j+=String(stream_httpd?81:0);
  j+=",\"measurement_locked\":"; j+=(measurement_locked?"true":"false");
  if(s){
    j+=",\"framesize\":"+String((int)s->status.framesize);
    j+=",\"aec\":"+String((int)s->status.aec);
    j+=",\"aec_value\":"+String((int)s->status.aec_value);
    j+=",\"agc\":"+String((int)s->status.agc);
    j+=",\"agc_gain\":"+String((int)s->status.agc_gain);
    j+=",\"awb\":"+String((int)s->status.awb);
  }
  j+="}"; return j;
}

static esp_err_t status_handler(httpd_req_t *req){return send_json(req,status_json());}

static esp_err_t capture_handler(httpd_req_t *req){
  camera_fb_t *fb=esp_camera_fb_get();
  if(!fb){ Serial.println("CAM capture failed: no frame buffer"); return httpd_resp_send_500(req); }
  uint8_t *jpg=fb->buf; size_t jpg_len=fb->len; bool converted=false;
  if(fb->format!=PIXFORMAT_JPEG){ converted=frame2jpg(fb,82,&jpg,&jpg_len); }
  esp_err_t res=ESP_FAIL;
  if(fb->format==PIXFORMAT_JPEG || converted){
    httpd_resp_set_type(req,"image/jpeg");
    httpd_resp_set_hdr(req,"Cache-Control","no-store");
    res=httpd_resp_send(req,(const char*)jpg,jpg_len);
  }
  if(converted) free(jpg);
  esp_camera_fb_return(fb);
  return res;
}

static esp_err_t stream_handler(httpd_req_t *req){
  static const char *TYPE="multipart/x-mixed-replace;boundary=frame";
  static const char *BOUNDARY="\r\n--frame\r\n";
  static const char *PART="Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n";
  httpd_resp_set_type(req,TYPE);
  httpd_resp_set_hdr(req,"Cache-Control","no-store");
  httpd_resp_set_hdr(req,"Access-Control-Allow-Origin","*");
  char hdr[80];
  while(true){
    camera_fb_t *fb=esp_camera_fb_get();
    if(!fb){ Serial.println("CAM stream stopped: no frame buffer"); break; }
    uint8_t *jpg=fb->buf; size_t jpg_len=fb->len; bool converted=false;
    if(fb->format!=PIXFORMAT_JPEG) converted=frame2jpg(fb,80,&jpg,&jpg_len);
    if(fb->format==PIXFORMAT_JPEG || converted){
      if(httpd_resp_send_chunk(req,BOUNDARY,strlen(BOUNDARY))!=ESP_OK){ if(converted)free(jpg); esp_camera_fb_return(fb); break; }
      int n=snprintf(hdr,sizeof(hdr),PART,(unsigned)jpg_len);
      if(httpd_resp_send_chunk(req,hdr,n)!=ESP_OK || httpd_resp_send_chunk(req,(const char*)jpg,jpg_len)!=ESP_OK){ if(converted)free(jpg); esp_camera_fb_return(fb); break; }
    }
    if(converted) free(jpg); esp_camera_fb_return(fb);
    delay(1);
  }
  return ESP_OK;
}

static esp_err_t stream_redirect_handler(httpd_req_t *req){
  String location="http://"; location+=WiFi.localIP().toString(); location+=":81/stream";
  httpd_resp_set_status(req,"307 Temporary Redirect");
  httpd_resp_set_hdr(req,"Location",location.c_str());
  return httpd_resp_send(req,NULL,0);
}

static int query_int(httpd_req_t *req,const char *key,int def){
  char q[160]; if(httpd_req_get_url_query_str(req,q,sizeof(q))!=ESP_OK)return def;
  char v[24]; if(httpd_query_key_value(q,key,v,sizeof(v))!=ESP_OK)return def; return atoi(v);
}
static String query_str(httpd_req_t *req,const char *key){
  char q[160]; if(httpd_req_get_url_query_str(req,q,sizeof(q))!=ESP_OK)return "";
  char v[40]; if(httpd_query_key_value(q,key,v,sizeof(v))!=ESP_OK)return ""; return String(v);
}

static esp_err_t control_handler(httpd_req_t *req){
  sensor_t *s=esp_camera_sensor_get(); if(!s)return httpd_resp_send_500(req);
  String var=query_str(req,"var"); int val=query_int(req,"val",0); int rc=-1;
  if(var=="framesize") rc=s->set_framesize(s,(framesize_t)val);
  else if(var=="quality") rc=s->set_quality(s,val);
  else if(var=="brightness") rc=s->set_brightness(s,val);
  else if(var=="contrast") rc=s->set_contrast(s,val);
  else if(var=="saturation") rc=s->set_saturation(s,val);
  else if(var=="aec") rc=s->set_exposure_ctrl(s,val);
  else if(var=="aec_value") rc=s->set_aec_value(s,val);
  else if(var=="agc") rc=s->set_gain_ctrl(s,val);
  else if(var=="agc_gain") rc=s->set_agc_gain(s,val);
  else if(var=="awb") rc=s->set_whitebal(s,val);
  else if(var=="awb_gain") rc=s->set_awb_gain(s,val);
  else if(var=="wb_mode") rc=s->set_wb_mode(s,val);
  else if(var=="hmirror") rc=s->set_hmirror(s,val);
  else if(var=="vflip") rc=s->set_vflip(s,val);
  if(rc<0){ httpd_resp_set_status(req,"400 Bad Request"); return send_json(req,"{\"ok\":false}"); }
  return send_json(req,"{\"ok\":true}");
}

static esp_err_t lock_handler(httpd_req_t *req){
  sensor_t *s=esp_camera_sensor_get(); if(!s)return httpd_resp_send_500(req);
  // Switching the automatic loops off preserves their current sensor-register
  // values.  Do not write status.aec_value/agc_gain back afterwards: those are
  // cached manual settings and need not equal the latest automatically selected
  // exposure/gain.
  int rc=0;
  rc|=s->set_exposure_ctrl(s,0); rc|=s->set_gain_ctrl(s,0);
  rc|=s->set_whitebal(s,0); rc|=s->set_awb_gain(s,0);
  measurement_locked=(rc==0 && !s->status.aec && !s->status.agc && !s->status.awb);
  if(!measurement_locked){ httpd_resp_set_status(req,"500 Internal Server Error"); }
  return send_json(req,status_json());
}
static esp_err_t auto_handler(httpd_req_t *req){
  sensor_t *s=esp_camera_sensor_get(); if(!s)return httpd_resp_send_500(req);
  int rc=0;
  rc|=s->set_exposure_ctrl(s,1); rc|=s->set_gain_ctrl(s,1);
  rc|=s->set_whitebal(s,1); rc|=s->set_awb_gain(s,1);
  measurement_locked=false;
  if(rc!=0 || !s->status.aec || !s->status.agc || !s->status.awb){ httpd_resp_set_status(req,"500 Internal Server Error"); }
  return send_json(req,status_json());
}

static void register_uri(httpd_handle_t server,const char *uri,httpd_method_t method,esp_err_t (*handler)(httpd_req_t *)){
  httpd_uri_t u={}; u.uri=uri; u.method=method; u.handler=handler; u.user_ctx=NULL; httpd_register_uri_handler(server,&u);
}
static bool start_servers(){
  // ESP-IDF dispatches URI handlers in the server task.  An endless MJPEG
  // handler on port 80 would therefore block AUTO/FIX/status.  Keep short
  // control requests on port 80 and run MJPEG on its own task/port 81.
  httpd_config_t control_cfg=HTTPD_DEFAULT_CONFIG();
  control_cfg.max_uri_handlers=10; control_cfg.stack_size=8192; control_cfg.lru_purge_enable=true;
  if(httpd_start(&control_httpd,&control_cfg)!=ESP_OK){ Serial.println("HTTP control server failed"); return false; }
  register_uri(control_httpd,"/api/v1/status",HTTP_GET,status_handler);
  register_uri(control_httpd,"/capture.jpg",HTTP_GET,capture_handler);
  register_uri(control_httpd,"/stream",HTTP_GET,stream_redirect_handler);
  register_uri(control_httpd,"/api/v1/control",HTTP_GET,control_handler);
  register_uri(control_httpd,"/api/v1/calbox/lock",HTTP_POST,lock_handler);
  register_uri(control_httpd,"/api/v1/calbox/auto",HTTP_POST,auto_handler);

  httpd_config_t stream_cfg=HTTPD_DEFAULT_CONFIG();
  stream_cfg.server_port=81; stream_cfg.ctrl_port=control_cfg.ctrl_port+1;
  stream_cfg.max_uri_handlers=2; stream_cfg.stack_size=8192; stream_cfg.lru_purge_enable=true;
  if(httpd_start(&stream_httpd,&stream_cfg)!=ESP_OK){ Serial.println("HTTP stream server failed - snapshot fallback remains available"); return true; }
  register_uri(stream_httpd,"/stream",HTTP_GET,stream_handler);
  Serial.println("HTTP control :80, MJPEG stream :81");
  return true;
}

static void init_camera(){
  camera_config_t c={};
  c.ledc_channel=LEDC_CHANNEL_0; c.ledc_timer=LEDC_TIMER_0;
  c.pin_d0=CAM_D0; c.pin_d1=CAM_D1; c.pin_d2=CAM_D2; c.pin_d3=CAM_D3;
  c.pin_d4=CAM_D4; c.pin_d5=CAM_D5; c.pin_d6=CAM_D6; c.pin_d7=CAM_D7;
  c.pin_xclk=CAM_XCLK; c.pin_pclk=CAM_PCLK; c.pin_vsync=CAM_VSYNC; c.pin_href=CAM_HREF;
  c.pin_sccb_sda=CAM_SIOD; c.pin_sccb_scl=CAM_SIOC; c.pin_pwdn=-1; c.pin_reset=-1;
  c.xclk_freq_hz=20000000; c.pixel_format=PIXFORMAT_JPEG;
  c.frame_size=FRAMESIZE_SVGA; // 800x600: enough for ArUco + low latency
  c.jpeg_quality=12; c.fb_count=2; c.grab_mode=CAMERA_GRAB_LATEST; c.fb_location=CAMERA_FB_IN_PSRAM;
  if(esp_camera_init(&c)!=ESP_OK){ Serial.println("CAM init failed"); while(true)delay(1000); }
  sensor_t *s=esp_camera_sensor_get(); if(s){ s->set_hmirror(s,0); s->set_vflip(s,0); }
  // A successful SCCB sensor probe does not prove that the parallel image-data
  // pins are correct.  Fetch one real frame before advertising the camera.
  camera_fb_t *probe=esp_camera_fb_get();
  if(!probe){ Serial.println("CAM frame probe failed - check XIAO data pin order and PSRAM"); while(true)delay(1000); }
  Serial.printf("CAM frame ready: %ux%u, %u bytes\n",probe->width,probe->height,(unsigned)probe->len);
  esp_camera_fb_return(probe);
}

static void discovery_tick(){
  int n=udp.parsePacket(); if(n<=0)return;
  char buf[80]; int r=udp.read(buf,sizeof(buf)-1); if(r<=0)return; buf[r]=0;
  if(String(buf)!="JOLIGHT_CALCAM_DISCOVER_V1")return;
  String j=status_json(); udp.beginPacket(udp.remoteIP(),udp.remotePort()); udp.print(j); udp.endPacket();
}

void setup(){
  Serial.begin(115200); delay(300);
  init_camera();
  WiFi.mode(WIFI_STA); WiFi.setSleep(false); WiFi.begin(CALCAM_WIFI_SSID,CALCAM_WIFI_PASSWORD);
  Serial.print("WiFi"); while(WiFi.status()!=WL_CONNECTED){delay(300);Serial.print(".");}
  Serial.println(); Serial.println(WiFi.localIP());
  MDNS.begin("jolight-calcam"); MDNS.addService("http","tcp",80);
  udp.begin(DISCOVERY_PORT);
  if(!start_servers()){ while(true)delay(1000); }
  Serial.println("JoLight CalCam ready");
}

void loop(){ discovery_tick(); delay(5); }
