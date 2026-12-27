import shutil
import subprocess

import pytest

from tutor.audio import TAXA, ler_wav


@pytest.fixture(scope="session")
def pergunta(tmp_path_factory):
    """Uma frase sintetizada pela voz do Windows, só para o VAD ouvir fala de verdade."""
    if not shutil.which("powershell"):
        pytest.skip("precisa da voz do Windows")
    destino = tmp_path_factory.mktemp("voz") / "p.wav"
    formato = f"New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo({TAXA},16,1)"
    subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Add-Type -AssemblyName System.Speech;"
         "$v = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
         f"$v.SetOutputToWaveFile('{destino}', ({formato}));"
         "$v.Speak('What is seven times eight?'); $v.Dispose()"],
        check=True,
    )
    return ler_wav(destino)
