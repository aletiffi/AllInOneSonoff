#include <FastLED.h>
#include <ColorLogic.h>
#include "LedStrip.h"
#include "Config.h"
#include "Settings.h"
#include "Device.h"
#include "Mqtt.h"

// FastLED counters (FASTLED_DEBUG_COUNT_FRAME_RETRIES): complete frames and abandoned attempts
extern uint32_t _frame_cnt;
extern uint32_t _retry_cnt;

static CRGB leds[NUM_LEDS];

// WS2811 800 kHz timings (as FastLED's WS2811), bytes sent as they are (RGB): the order of the strip
// is applied in SetLedStrip, so a single controller serves every order (a second controller in the
// firmware made the WiFi of the R1 disconnect, 45.6.1.0). Last parameter: wait before a new frame
// and before retrying one interrupted by the WiFi. FastLED's 85 us are not enough for the recent
// WS2812B (reset > 280 us): the interrupted frame and the retry were joined and the colors shifted
static ClocklessController<SONOFF_R1_IO, C_NS(320), C_NS(320), C_NS(640), RGB, 0, false, 300> ledController;

// Color correction of the strip (FastLED's TypicalLEDStrip), applied here to the red, green and blue
// channels before they are reordered
static const CRGB colorCorrection = CRGB(TypicalLEDStrip);
static bool ledStripStarted          = false;
static int effectSelected            = EFFECT_SOLID;
static uint8_t randomEffectStep      = 0;
static unsigned long lastTimeRgbPlay = 0;
static unsigned long lastEffectPublish = 0;

// During an effect the color changes every 250 ms: it is published (and logged) at most this often,
// so Home Assistant follows the color without flooding MQTT and its database
#define T_EFFECT_PUBLISH          T_5S

static uint8_t RandomByte(uint8_t n) {
  return (uint8_t) random(0, n);
}

// effectStep: automatic step of an effect (publication limited), otherwise a requested change (always published)
static void SetLedStrip(byte red, byte green, byte blue, byte brightness, bool effectStep = false) {
  if (!ledStripStarted) {
    return;
  }
  Rgb wire = color_to_wire_order({scale8(red, colorCorrection.r), scale8(green, colorCorrection.g),
                                  scale8(blue, colorCorrection.b)}, colorOrder);
  fill_solid(leds, NUM_LEDS, CRGB(wire.r, wire.g, wire.b));
  FastLED.setBrightness(brightness);
  uint32_t frames = _frame_cnt;
  uint32_t retries = _retry_cnt;
  FastLED.show();
  if (_frame_cnt == frames) {
    Serial.println("LedStrip: frame not sent, " + String(_retry_cnt - retries) + " attempts interrupted by the WiFi");
  } else if (_retry_cnt != retries && !effectStep) {
    // Not for the effect steps (every 250 ms): one interrupted attempt is normal there
    Serial.println("LedStrip: frame sent after " + String(_retry_cnt - retries) + " interrupted attempts");
  }
  if (effectStep && millis() - lastEffectPublish < T_EFFECT_PUBLISH) {
    return;
  }
  lastEffectPublish = millis();
  Serial.println("LedStrip updated -> R:" + String(red) + " G:" + String(green) + " B:" + String(blue) + " Brightness:" + String(brightness));
  PublishState();
}

static void RgbEffectPlay() {
  if (effectSelected != EFFECT_RANDOM) {
    return;
  }
  Rgb color = {Red.Val, Green.Val, Blue.Val};
  random_effect_tick(&randomEffectStep, &color, INCREMENT_STEP, RandomByte);
  Red.Val = color.r;
  Green.Val = color.g;
  Blue.Val = color.b;
  SetLedStrip(Red.Val, Green.Val, Blue.Val, Brightness.Val, true);
}

void LedStrip_Begin() {
  // R1 only (the R2 has no LedStrip mode), single FastLED controller (see ledController)
  pinMode(SONOFF_R1_IO, OUTPUT);
  FastLED.addLeds(&ledController, leds, NUM_LEDS);
  Serial.println("LedStrip: color order " + String(ColorOrderName()));
  FastLED.clear();
  FastLED.show();
  ledStripStarted = true;
  randomSeed(micros());
}

void LedStrip_Loop() {
  if (ledStripStarted && effectSelected != EFFECT_SOLID && IsOn()) {
    if (millis() - lastTimeRgbPlay >= T_250MS) {
      lastTimeRgbPlay = millis();
      RgbEffectPlay();
    }
  }
}

void LedStrip_Show() {
  SetLedStrip(Red.Val, Green.Val, Blue.Val, Brightness.Val);
}

void LedStrip_Off() {
  if (ledStripStarted) {
    FastLED.clear();
    FastLED.show();
  }
  effectSelected = EFFECT_SOLID;
}

bool LedStrip_SetColorHex(const String& color) {
  Rgb rgb;
  if (!color_from_hex(color.c_str(), &rgb)) {
    return false;
  }
  Red.Val = rgb.r;
  Green.Val = rgb.g;
  Blue.Val = rgb.b;
  return true;
}

String LedStrip_ColorHex() {
  char color[8];
  color_to_hex({Red.Val, Green.Val, Blue.Val}, color);
  return String(color);
}

bool LedStrip_SelectEffect(const String& effect) {
  int e = effect_from_name(effect.c_str());
  if (e < 0) {
    return false;
  }
  effectSelected = e;
  return true;
}

int LedStrip_Effect() {
  return effectSelected;
}

String LedStrip_EffectName() {
  return effect_name(effectSelected);
}
