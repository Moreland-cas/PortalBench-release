// Door outputs are installed by the PBench device module. Door state is not a
// prerequisite for movement, so mapspawn does not need a pre-PBench event
// recorder. This keeps the elevator wait free of benchmark-owned hooks.

function PBenchPrintMapspawnReady() {
      local begin = "__PBENCH_EVENT_JSON_BEGIN__";
      local end = "__PBENCH_EVENT_JSON_END__";
      local json = "{";
      json += "\"event_type\":\"mapspawn_ready\"";
      json += ",\"life_time\":" + Time();
      json += ",\"source\":\"mapspawn.nut\"";
      json += "}";
      printl(begin + json + end);
  }

  PBenchPrintMapspawnReady();
