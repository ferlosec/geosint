"""Regenerate the binary test fixtures. Deterministic except for C2PA signing time.

    python tests/fixtures/make_fixtures.py

c2pa/es256_* are the public test certificates from contentauth/c2pa-python (Apache-2.0).
"""

import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

HERE = Path(__file__).parent


def scene(w=320, h=240, seed=1) -> Image.Image:
    rng = np.random.default_rng(seed)
    base = np.zeros((h, w, 3), np.float32)
    base[: h // 2] = (120, 170, 220)
    base[h // 2 :] = (90, 120, 70)
    base += rng.normal(0, 12, base.shape)
    im = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(im)
    d.rectangle([40, 70, 130, 165], fill=(200, 190, 170))
    d.rectangle([170, 60, 260, 165], fill=(180, 90, 80))
    return im


def c2pa_ai(dest: Path) -> None:
    import c2pa

    src = HERE / "_plain.jpg"
    scene(seed=3).save(src, "JPEG", quality=90)
    manifest = {
        "claim_generator_info": [{"name": "geosint-test-generator", "version": "1.0"}],
        "title": "c2pa_ai.jpg",
        "assertions": [
            {
                "label": "c2pa.actions",
                "data": {
                    "actions": [
                        {
                            "action": "c2pa.created",
                            "digitalSourceType": "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia",
                            "softwareAgent": {"name": "OpenAI gpt-image-1"},
                        }
                    ]
                },
            }
        ],
    }
    info = c2pa.C2paSignerInfo(
        alg=b"es256",
        sign_cert=(HERE / "c2pa" / "es256_certs.pem").read_bytes(),
        private_key=(HERE / "c2pa" / "es256_private.key").read_bytes(),
        ta_url=None,
    )
    signer = c2pa.Signer.from_info(info)
    with c2pa.Builder(json.dumps(manifest)) as b:
        b.sign_file(str(src), str(dest), signer)
    src.unlink()


if __name__ == "__main__":
    # PNG with Stable Diffusion WebUI parameters
    meta = PngInfo()
    meta.add_text("parameters", "a street at dusk\nNegative prompt: blur\nSteps: 30, Sampler: DPM++ 2M Karras, CFG scale: 7, Seed: 1, Size: 640x480, Model hash: 31e35c80fc, Model: sd_xl_base_1.0, Version: v1.6.0 <lora:citystyle_v2:0.8>")
    scene().save(HERE / "sd_params.png", pnginfo=meta)
    # PNG with a ComfyUI prompt graph
    meta = PngInfo()
    meta.add_text("prompt", json.dumps({"4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "flux1-dev.safetensors"}}, "10": {"class_type": "LoraLoader", "inputs": {"lora_name": "harbour_lora.safetensors"}}}))
    scene(seed=2).save(HERE / "comfyui.png", pnginfo=meta)
    # plain PNG, no metadata
    scene(seed=4).save(HERE / "plain.png")
    c2pa_ai(HERE / "c2pa_ai.jpg")
    print("ok")
