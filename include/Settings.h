#ifndef Settings_h
#define Settings_h

#include <Arduino.h>
#include <StoreStrings.h>
#include <SettingsLogic.h>
#include <ColorLogic.h>

#define NUM_WIFI_SETTINGS         13
#define NUM_STATE_SETTINGS        5

struct WifiSetup {
  String Name;
  String Val;
};

struct Setting {
  String Name;
  byte Val;
};

// Settings saved in the first EEPROM partition (order = EEPROM layout)
extern WifiSetup Hostname;
extern WifiSetup Ssid;
extern WifiSetup Password;
extern WifiSetup MqttSubTopic;
extern WifiSetup MqttPubTopic;
extern WifiSetup MqttServer;
extern WifiSetup MqttUser;
extern WifiSetup MqttPassword;
extern WifiSetup OtaUrl;
extern WifiSetup DeviceMode;
extern WifiSetup ApPassword;
extern WifiSetup SonoffModel;
extern WifiSetup ColorOrderSetting;
extern WifiSetup* WifiSettings[NUM_WIFI_SETTINGS];

// Last state saved in the second EEPROM partition
extern Setting SwitchState;
extern Setting Red;
extern Setting Green;
extern Setting Blue;
extern Setting Brightness;
extern Setting* StateSettings[NUM_STATE_SETTINGS];

extern StoreStrings mem;
extern DeviceModes deviceMode;
extern SonoffModels sonoffModel;
extern ColorOrder colorOrder;
extern bool wifiConfigured;
extern bool mqttConfigured;

void Settings_Begin();
void SaveSettingsInEeprom();
void LoadSettingsFromEeprom();
// wifiConfigured and mqttConfigured from the settings in RAM (after loading or changing them)
void Settings_UpdateFlags();
void SaveStateInEeprom();
void LoadStateFromEeprom();
const char* DeviceModeName();
// "R1" or "R2"
const char* SonoffModelName();
// Order of the color channels of the strip: "RGB", "GRB", "BRG", ...
const char* ColorOrderName();

#endif
