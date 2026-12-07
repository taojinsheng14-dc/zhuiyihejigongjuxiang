#include <HID-Project.h>

String line;

void reply(const __FlashStringHelper *message) {
  Serial.println(message);
}

void setup() {
  Mouse.begin();
  Serial.begin(115200);
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c != '\n') {
      if (line.length() < 63) line += c;
      continue;
    }
    line.trim();
    if (line == "PING") reply(F("PONG MIR_HW_MOUSE_V1"));
    else if (line == "RELEASE") {
      Mouse.release(MOUSE_LEFT | MOUSE_RIGHT);
          reply(F("OK"));
    } else if (line.startsWith("MOVE ")) {
      int split = line.indexOf(' ', 5);
      if (split < 0) reply(F("ERR MOVE"));
      else {
        long x = line.substring(5, split).toInt();
        long y = line.substring(split + 1).toInt();
        if (x < 0 || x > 32767 || y < 0 || y > 32767) reply(F("ERR RANGE"));
        else { AbsoluteMouse.moveTo((int)(2 * x - 32768), (int)(2 * y - 32768)); reply(F("OK")); }
      }
    } else if (line == "DOWN L") { Mouse.press(MOUSE_LEFT); reply(F("OK")); }
    else if (line == "DOWN R") { Mouse.press(MOUSE_RIGHT); reply(F("OK")); }
    else if (line == "UP L") { Mouse.release(MOUSE_LEFT); reply(F("OK")); }
    else if (line == "UP R") { Mouse.release(MOUSE_RIGHT); reply(F("OK")); }
    else reply(F("ERR COMMAND"));
    line = "";
  }
}
