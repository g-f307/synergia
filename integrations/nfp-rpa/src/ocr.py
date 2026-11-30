"""Local image-only OCR helper. No credentials, files, logs or HTTP service."""
import contextlib
import io
import json
import os
import re
import sys

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"
os.environ["ORT_NUM_THREADS"] = "1"

def recognize(image):
    import onnxruntime
    onnxruntime.disable_telemetry_events()
    import ddddocr
    from PIL import Image, ImageOps
    
    if not image or len(image) > 1024 * 1024:
        return {"status": "invalid_image"}
    
    try:
        with Image.open(io.BytesIO(image)) as source:
            if source.width > 2048 or source.height > 512:
                return {"status": "invalid_image"}
            source.verify()
            
            # --- PRÉ-PROCESSAMENTO (A MÁGICA DO SCRIPT DO CHEFE) ---
            # 1. Abre a imagem e converte para RGB
            img = Image.open(io.BytesIO(image)).convert("RGB")
            
            # 2. Upscale (dobra o tamanho, ajuda o ddddocr)
            img = img.resize((img.width * 3, img.height * 3), Image.Resampling.LANCZOS)
            
            # 3. Adiciona uma borda branca (evita que o ddddocr corte as pontas)
            img = ImageOps.expand(img, border=15, fill=(255, 255, 255))
            
            # 4. Converte para buffer para o ddddocr
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            processed_image = buf.getvalue()
            # --------------------------------------------------------

    except Exception:
        return {"status": "invalid_image"}

    outputs = []
    for beta in (False, True):
        # Tenta com os dois modelos do ddddocr (default e beta)
        reader = ddddocr.DdddOcr(show_ad=False, beta=beta, use_gpu=False)
        text = str(reader.classification(processed_image)).strip()
        
        # Limpa o texto (o ddddocr às vezes retorna caracteres estranhos)
        text = re.sub(r"[^A-Za-z0-9]", "", text)
        
        if not re.fullmatch(r"[A-Za-z0-9]{4,5}", text):
            return {"status": "uncertain"}
        outputs.append(text)
        del reader
        
    if outputs[0] != outputs[1]:
        return {"status": "uncertain"}
    return {"status": "ok", "text": outputs[0]}

if __name__ == "__main__":
    # Only the bounded machine-readable result reaches the parent process.
    try:
        raw = sys.stdin.buffer.read(1024 * 1024 + 1)
        with open(os.devnull, "w") as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                result = recognize(raw)
    except Exception:
        result = {"status": "unavailable"}
    sys.stdout.write(json.dumps(result))