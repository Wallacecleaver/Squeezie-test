#!/usr/bin/env python3
"""Découpe les moments les plus forts d'une vidéo en clips verticaux.
Usage : python clips.py video.mp4 [--nb 5] [--duree 70]
Prérequis : ffmpeg installé, et `pip install numpy`
"""
import argparse, subprocess, sys
from pathlib import Path
import numpy as np

def volume_par_seconde(video, sr=8000):
    cmd = ["ffmpeg", "-v", "error", "-i", video, "-vn", "-ac", "1",
           "-ar", str(sr), "-f", "s16le", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    vol = []
    while bloc := p.stdout.read(sr * 2):
        x = np.frombuffer(bloc[:len(bloc) // 2 * 2], dtype=np.int16).astype(np.float32)
        if x.size:
            vol.append(np.sqrt(np.mean(x ** 2)))
    if p.wait() != 0 or not vol:
        sys.exit("Impossible de lire l'audio de cette vidéo.")
    return np.array(vol)

def meilleurs_moments(vol, nb, duree):
    if len(vol) <= duree:
        return [0]
    pics = np.maximum(vol - np.median(vol), 0)
    cumul = np.concatenate(([0], np.cumsum(pics)))
    scores = cumul[duree:] - cumul[:-duree]
    debuts = []
    for i in np.argsort(scores)[::-1]:
        if all(abs(i - d) >= duree for d in debuts):
            debuts.append(int(i))
        if len(debuts) == nb:
            break
    return debuts

def exporter(video, debut, duree, sortie):
    # Vidéo entière au centre, fond flou derrière (1080x1920)
    filtre = ("[0:v]split[a][b];"
              "[a]scale=1080:1920:force_original_aspect_ratio=increase,"
              "crop=1080:1920,boxblur=20:2[fond];"
              "[b]scale=1080:-2[avant];"
              "[fond][avant]overlay=(W-w)/2:(H-h)/2[v]")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(debut), "-i", video,
                    "-t", str(duree), "-filter_complex", filtre,
                    "-map", "[v]", "-map", "0:a:0", "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(sortie)], check=True)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--nb", type=int, default=5, help="nombre de clips")
    ap.add_argument("--duree", type=int, default=70, help="secondes par clip")
    a = ap.parse_args()
    dossier = Path("clips")
    dossier.mkdir(exist_ok=True)
    debuts = meilleurs_moments(volume_par_seconde(a.video), a.nb, a.duree)
    for n, d in enumerate(debuts, 1):
        sortie = dossier / f"{Path(a.video).stem}_{n:02d}.mp4"
        exporter(a.video, d, a.duree, sortie)
        print(f"{sortie}  (début : {d//3600:02d}:{d%3600//60:02d}:{d%60:02d})")

if __name__ == "__main__":
    main()
