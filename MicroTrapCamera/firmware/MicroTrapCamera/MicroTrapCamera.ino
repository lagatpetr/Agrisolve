#include <WiFi.h>
#include <WiFiManager.h>
#include <Preferences.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <ArduinoJson.h>
#include "esp_camera.h"
#include "roots.h"
Preferences prefs;
String server, machine, token;
const int LED=4;
void configure(bool force=false){
  digitalWrite(LED,LOW);
  prefs.begin("microtrap",false);
  server=prefs.getString("server",""); machine=prefs.getString("machine","MT-001"); token=prefs.getString("token","");
  WiFiManager wm;
  WiFiManagerParameter url("server","HTTPS server URL",server.c_str(),150), id("machine","Machine ID",machine.c_str(),40), key("key","Device key",token.c_str(),64);
  wm.addParameter(&url); wm.addParameter(&id); wm.addParameter(&key);
  wm.setConfigPortalTimeout(180); wm.setConnectTimeout(20);
  String suffix=String((uint32_t)ESP.getEfuseMac(),HEX); String ap="MicroTrap-CAM-"+suffix; String pass="MT-"+suffix+"42";
  Serial.printf("Setup WiFi: %s\nPassword: %s\nPortal: http://192.168.4.1\n",ap.c_str(),pass.c_str());
  bool ok=(force||server.isEmpty()||token.isEmpty())?wm.startConfigPortal(ap.c_str(),pass.c_str()):wm.autoConnect(ap.c_str(),pass.c_str());
  if(!ok){prefs.end(); ESP.restart();}
  server=url.getValue(); server.trim(); while(server.endsWith("/"))server.remove(server.length()-1);
  machine=id.getValue(); machine.trim(); machine.toUpperCase(); token=key.getValue(); token.trim();
  prefs.putString("server",server); prefs.putString("machine",machine); prefs.putString("token",token); prefs.end();
  Serial.printf("WiFi: %s\nIP: %s\nServer: %s\nMachine: %s\n",WiFi.SSID().c_str(),WiFi.localIP().toString().c_str(),server.c_str(),machine.c_str());
  if(!server.startsWith("https://")||token.length()<32){Serial.println("HTTPS URL and device key required"); delay(1000); configure(true);}
}
void initCamera(){
 camera_config_t c={}; c.ledc_channel=LEDC_CHANNEL_0; c.ledc_timer=LEDC_TIMER_0;
 c.pin_d0=5;c.pin_d1=18;c.pin_d2=19;c.pin_d3=21;c.pin_d4=36;c.pin_d5=39;c.pin_d6=34;c.pin_d7=35;
 c.pin_xclk=0;c.pin_pclk=22;c.pin_vsync=25;c.pin_href=23;c.pin_sccb_sda=26;c.pin_sccb_scl=27;c.pin_pwdn=32;c.pin_reset=-1;
 c.xclk_freq_hz=20000000;c.pixel_format=PIXFORMAT_JPEG;c.frame_size=psramFound()?FRAMESIZE_UXGA:FRAMESIZE_VGA;c.jpeg_quality=12;c.fb_count=1;c.fb_location=psramFound()?CAMERA_FB_IN_PSRAM:CAMERA_FB_IN_DRAM;c.grab_mode=CAMERA_GRAB_WHEN_EMPTY;
 esp_err_t e=esp_camera_init(&c); if(e!=ESP_OK){Serial.printf("Camera error: 0x%x\n",e);while(true)delay(1000);}
}
int call(String path,String &response,uint8_t* data=nullptr,size_t size=0,bool post=false){
 WiFiClientSecure client; client.setCACert(ROOTS); HTTPClient http; http.setTimeout(15000); http.setConnectTimeout(10000);
 if(!http.begin(client,server+"/api/device/"+machine+path))return -1;
 http.addHeader("X-Device-Key",token); if(data)http.addHeader("Content-Type","image/jpeg");
 int code=post?http.POST(data,size):http.GET(); if(code>0)response=http.getString(); http.end(); Serial.printf("%s -> %d\n",path.c_str(),code);return code;
}
void setup(){Serial.begin(115200);pinMode(LED,OUTPUT);digitalWrite(LED,LOW);WiFi.mode(WIFI_STA);configure();configTime(0,0,"pool.ntp.org","time.google.com");initCamera();}
void loop(){
 if(Serial.available()&&Serial.read()=='W'){configure(true);configTime(0,0,"pool.ntp.org","time.google.com");}
 if(WiFi.status()!=WL_CONNECTED){digitalWrite(LED,LOW);WiFi.reconnect();delay(3000);return;}
 if(time(nullptr)<1700000000){delay(1000);return;}
 String reply; if(call("/next",reply)==200){JsonDocument doc;if(!deserializeJson(doc,reply)){int id=doc["id"]|0;String action=doc["action"]|"idle";if(id>0){
 if(action=="light_on"||action=="light_off"){digitalWrite(LED,action=="light_on"?HIGH:LOW);call("/ack/"+String(id),reply,nullptr,0,true);}
 else if(action=="capture"){camera_fb_t* old=esp_camera_fb_get();if(old)esp_camera_fb_return(old);delay(150);camera_fb_t* f=esp_camera_fb_get();if(f){call("/photo/"+String(id),reply,f->buf,f->len,true);esp_camera_fb_return(f);}else Serial.println("Capture failed");}
 }}}delay(2500);
}
