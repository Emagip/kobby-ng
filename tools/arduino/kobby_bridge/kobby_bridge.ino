// USB <-> inverted-TTL serial bridge for the NEC pager programming port.
//
// The pager (like the NEC 21A "Skyper") talks idle-low, inverted TTL serial;
// an ordinary USB-serial adapter talks idle-high. This sketch receives on the
// Arduino's USB serial and re-sends on a software serial port with inverted
// logic, and the other way round. It passes whole frames through untouched:
// 7E1 and 8N1 frames are the same length, so a 7E1 byte simply arrives with
// its parity bit as bit 7. Set the PC side to 1200 8N1 (tools/pager_serial.py)
// or 1200 7E1 (NEC's own UCP software); both work.
//
// Boards: Uno, Nano, Pro Mini (AVR). Wiring, for a 5 V board:
//   D11 (to pager)  -- 1k --+-- pager RX pad      (divider: about 3.3 V high)
//                           2k2 (or 2k)
//                           |
//                          GND
//   D10 (from pager) ------- pager TX pad          (pager's ~3 V high reads as HIGH)
//   GND ---------------------pager GND pad
// For a 3.3 V Pro Mini, connect D11 straight to pager RX (no divider).
// Never connect the Arduino's 5V to the pager.

#include <SoftwareSerial.h>

const long BAUD = 1200;           // pager side; NEC UCP uses 1200 bit/s
// Inverted (idle-low) by default; build with -DINVERT_LOGIC=0 for normal polarity:
//   arduino-cli compile --fqbn arduino:avr:uno --build-property build.extra_flags=-DINVERT_LOGIC=0 ...
#ifndef INVERT_LOGIC
#define INVERT_LOGIC 1
#endif
const bool INVERT = INVERT_LOGIC;
const uint8_t PAGER_RX_PIN = 10;  // from pager TX
const uint8_t PAGER_TX_PIN = 11;  // to pager RX

SoftwareSerial pager(PAGER_RX_PIN, PAGER_TX_PIN, INVERT);
unsigned long ledOffAt = 0;

void activity() {
  digitalWrite(LED_BUILTIN, HIGH);
  ledOffAt = millis() + 30;
}

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  // Show the polarity at power-up: 1 blink = inverted, 2 blinks = normal.
  for (int i = 0; i < (INVERT ? 1 : 2); i++) {
    digitalWrite(LED_BUILTIN, HIGH);
    delay(250);
    digitalWrite(LED_BUILTIN, LOW);
    delay(250);
  }
  Serial.begin(BAUD);  // PC side at the same rate, so a DOS program's timing is preserved
  pager.begin(BAUD);
  // The pager's TX idles low and only drives one way: it needs a pull-up to show
  // its high bits (measured with kobby_scope). SoftwareSerial only enables the
  // pull-up in normal mode, so do it here for inverted mode too.
  pinMode(PAGER_RX_PIN, INPUT_PULLUP);
  pager.listen();
}

void loop() {
  // SoftwareSerial is half duplex (it can't receive while it sends), which
  // suits a command/response programming protocol.
  while (Serial.available()) {
    pager.write((uint8_t)Serial.read());
    activity();
  }
  while (pager.available()) {
    Serial.write((uint8_t)pager.read());
    activity();
  }
  if (ledOffAt && (long)(millis() - ledOffAt) >= 0) {
    digitalWrite(LED_BUILTIN, LOW);
    ledOffAt = 0;
  }
}
