#include <Arduino.h>
#include "state.h"

volatile SystemState currentState = STATE_SETUP;

static const char* kStateNames[] = {
  "SETUP", "PROVISIONING", "IDLE", "LISTENING", "PROCESSING", "RESPONDING"
};

const char* stateName(SystemState s) {
  return kStateNames[s];
}

void setState(SystemState newState) {
  SystemState old = currentState;
  currentState = newState;
  Serial.printf("[STATE] %s -> %s\n", kStateNames[old], kStateNames[newState]);
}
