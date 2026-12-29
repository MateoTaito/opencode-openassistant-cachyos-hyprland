-- Generado por `openassistant render-binds`. No editar a mano.
-- Ajusta los atajos en ~/.config/openassistant/config.toml y vuelve a ejecutar
-- `openassistant render-binds`.
hl.bind("ALT + X", hl.dsp.exec_cmd("$HOME/.local/bin/openassistant toggle-screen"))
hl.bind("ALT + Z", hl.dsp.exec_cmd("noctalia msg panel-toggle mateotaito/openassistant:panel"))
hl.bind("ALT + C", hl.dsp.exec_cmd("$HOME/.local/bin/openassistant toggle-mic"))
hl.bind("ALT + V", hl.dsp.exec_cmd("$HOME/.local/bin/openassistant toggle-voice"))
hl.bind("ALT + B", hl.dsp.exec_cmd("$HOME/.local/bin/openassistant reset"))
hl.bind("ALT + N", hl.dsp.exec_cmd("$HOME/.local/bin/openassistant interrupt"))
hl.bind("ALT + bar", hl.dsp.exec_cmd("$HOME/.local/bin/openassistant ptt-start"))
hl.bind("ALT + bar", hl.dsp.exec_cmd("$HOME/.local/bin/openassistant ptt-stop"), { release = true })
