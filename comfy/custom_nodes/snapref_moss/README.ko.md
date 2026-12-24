# SnapRef Moss v4 Stable 사용법

MOSS-Image에서 캐릭터와 화풍을 한 노드로 지정합니다. 한 캐릭터의 그림을 여러 장 쓰거나 서로 다른 캐릭터 2~4명을 한 장면에 배치할 수 있습니다.

[English](README.md) · [예시와 모델 링크](../../README.md#snapref-moss) · [시작 워크플로우](workflows/snapref_moss_v4.json)

## 설치

1. 이 폴더를 `ComfyUI/custom_nodes/snapref_moss/`로 복사합니다. 바로 아래에 `__init__.py`가 있어야 합니다. Moss 노드는 한 벌만 설치합니다. Anima 노드는 함께 써도 됩니다.
2. [v4 어댑터](https://huggingface.co/0ppxnhximxr/SnapRef-Moss-v4/tree/main) 중 하나를 `ComfyUI/models/snapref_moss/`에 넣습니다.

   | 파일 | 용량 | 선택 기준 |
   |---|---|---|
   | `snapref_moss_v4.safetensors` | FP32 · 2.91 GB | 워크플로우 기본값 |
   | `snapref_moss_v4_fp8.safetensors` | FP8 · 740 MB | 다운로드 용량이 작습니다. 어댑터 메뉴에서 직접 선택하세요. |

3. ComfyUI 0.43.0 이상과 [MOSS-Image Base 파일](../../README.md#quick-start-for-snapref-moss)을 준비합니다. ComfyUI를 재시작하고 브라우저를 새로 고칩니다.

노드가 FP8 파일을 읽을 때 행렬을 BF16으로 복원합니다. 같은 시드에서도 세부 묘사가 달라질 수 있습니다. FP8로 다인 그림을 만들 때는 노드 **4.0.1** 이상을 쓰세요.

## 첫 그림 만들기

[Winter citrus](workflows/snapref_moss_v4.json)를 열고 어댑터를 고릅니다. 첫 카드에 인물 그림을 올리고 기본 프롬프트로 실행합니다. 장면을 바꿀 때는 동작과 배경, 구도를 적어 보세요. 기본 설정은 28스텝, CFG 4, Euler / simple, SLG 22번 블록입니다.

| 모드 | 카드에 넣을 그림 | 프롬프트에 쓸 내용 |
|---|---|---|
| **Character** | 같은 인물의 그림 한 장 이상 | 자세, 장면, 바꿀 복장 |
| **Character & Style** | 캐릭터와 화풍을 함께 가져올 그림 | 그 인물이 등장할 새 장면 |
| **Style** | 색감, 빛, 선을 가져올 그림 | 인물과 복장까지 포함한 장면 |
| **Mix** | 카드마다 **Char**, **Style**, **C&S** 역할 선택 | 인물별 동작과 상호작용 |

**SnapRef Moss**는 카드 8장까지 받습니다. **SnapRef Moss (Advanced)**는 `IMAGE` 입력 4개에 각각 `MASK`를 연결할 수 있습니다. Advanced에서 Mix를 쓰려면 입력 순서대로 `char,char,style,style`처럼 역할을 적습니다.

카드별 **Strength**와 **Fidelity**는 1.0부터 시작하세요. 카드의 Strength를 0으로 내리면 그 그림을 무시합니다.

**4.1.0 변경점** · Character & Style과 Mix에서는 **Character strength**와 **Style strength**로 인물과 화풍의 강도를 각각 조절합니다. 둘 다 1.0으로 시작하세요. 화풍을 덜 반영하려면 인물은 1.0에 두고 화풍만 0.6으로 낮춰 보세요. 두 값 모두 0부터 2까지 조절할 수 있고, 0이면 해당 역할만 꺼집니다. 화풍을 바꾸면 얼굴이나 구도도 달라질 수 있습니다.

기존 v4 가중치는 그대로 쓰세요. 노드를 교체한 뒤 ComfyUI를 재시작하고 브라우저를 새로고침하면 됩니다. 일반 노드는 기존 설정을 자동 변환합니다. 두 역할을 함께 쓰던 Style share 0.60은 인물 0.40과 화풍 0.60으로 열립니다. Advanced와 API에서는 `style_share`를 `-1`로 두면 새 조절값을 사용하고, 0~1이면 기존 비율을 사용합니다.

PRE1 파일은 [기존 워크플로우](workflows/snapref_moss.json)나 [Advanced](workflows/snapref_moss_advanced.json)에서 Character 모드로 사용합니다. PRE1은 한 인물만 지원합니다.

## 레퍼런스 활용법

**옷을 바꾸려면.** 기본으로는 그림의 옷이 그대로 따라옵니다. 프롬프트에 새 옷을 쓰고 Fidelity를 0.5~0.75로
낮춥니다. 0 가까이 내리면 캐릭터 자체가 흐트러집니다(머리, 귀, 얼굴이 달라짐).

**한 캐릭터의 그림 여러 장.** 얼굴 확대 그림과 전신 그림을 같이 넣으면 한 장만 넣을 때보다 낫습니다. 얼굴은
확대 그림에서, 몸과 옷은 전신 그림에서 옵니다. 그림은 한 장씩 따로 인코딩합니다.

**여러 인물을 그리려면** Same character를 Separate characters로 바꾸고 한 사람마다 Char 또는 C&S 카드 한 장을 지정하세요. Style 카드는 인원수에 포함되지 않습니다. “돛단배 위에 여자 두 명이 있다. 왼쪽 여자는 키를 쥐고 다른 여자는 양손으로 밧줄을 당긴다.”처럼 인원수와 각자의 동작을 적습니다.

**그림의 일부만 읽으려면.** Advanced 노드에 Load Image의 `MASK`를 연결합니다. 마스크 편집기에서 칠한 부분은
읽지 않습니다.

**LoRA와 같이.** 노드 앞이든 뒤든 됩니다. 레퍼런스는 실제로 샘플링할 모델로 인코딩하고, LoRA가 바뀌면 다시
인코딩합니다.

## 배경

캐릭터를 읽을 때만 배경 제거를 적용합니다. 화풍을 읽을 때는 배경을 유지합니다.

- **투명 배경** 그림은 그대로 씁니다. 가장 정확하고 아무것도 필요 없습니다.
- 그 밖의 그림은 **onnxruntime**이 설치돼 있으면 isnetis
  ([skytnt/anime-seg](https://huggingface.co/skytnt/anime-seg), Apache-2.0)로 배경을 지웁니다. 학습 때 쓴 것과 같은
  모델입니다. 모델 파일(약 170 MB)은 Hugging Face에서 한 번 받거나, `isnetis.onnx`를 `models/snapref_moss/`에 직접
  넣어 두면 됩니다.
- onnxruntime이 없으면 그림 전체를 읽고, 그렇게 했다는 것을 패널과 로그에 알립니다. 동작은 하지만 레퍼런스의
  배경이 결과에 묻어날 수 있습니다.

`SNAPREF_MOSS_NO_DOWNLOAD=1`이면 내려받지 않고, `SNAPREF_MOSS_ISNETIS=/경로/isnetis.onnx`로 파일을 지정할 수 있습니다.

## 알려진 한계

- **전신 장면**: 결과에서 얼굴이 작으면 레퍼런스와 덜 닮습니다.
- **레퍼런스 안의 글자**(서명, 워터마크)가 따라 나올 수 있습니다. 잘라 내거나 마스크로 가리세요.
- **잘 안 바뀌는 옷**: 일부 옷은 Fidelity를 낮춰도 남습니다. 우리 시험에서는 남성 캐릭터의 제복이 그랬습니다.
- 카드 순서가 사람 위치를 고정하지는 않습니다. 인물 간에 옷이나 장신구가 섞일 수 있습니다.
- ComfyUI 자체의 레퍼런스 latent(편집 모델용 조건)와 한 샘플러에서 같이 쓸 수 없습니다.
- 시험하지 않은 환경: Apple MPS, Intel XPU, `torch.compile`. Anima 노드가 이 환경에서 깨졌던 두 원인(장치 위의
  float64 연산, 어텐션 마스크의 `-inf`)은 코드에서 피했지만, 실제로 돌려 본 사람은 아직 없습니다.

## 메시지

| 메시지 | 뜻 |
|---|---|
| `no adapter file` | 어댑터를 `models/snapref_moss`에 넣고 R을 누르세요. |
| `is a SnapRef adapter for Anima` | Anima 노드용 파일입니다. |
| `works with MOSS-Image models only` | `MODEL` 입력이 다른 계열의 모델입니다. |
| `needs ComfyUI 0.43.0 or newer` | ComfyUI에 MOSS-Image는 있지만 참조 기능이 없는 옛 버전(0.42.x)입니다. ComfyUI를 업데이트하세요. |
| `does not fit this ComfyUI's MOSS-Image code` | 이 노드가 붙는 ComfyUI 코드가 바뀌었습니다. 노드를 업데이트하세요. |
| `the VAE gave a latent of shape ...` | MOSS-Image에 맞는 VAE를 연결하세요. |
| `background 'remove' needs a foreground mask` | onnxruntime을 설치하거나, 마스크를 연결하거나, `auto` / `keep`을 고르세요. |
| `cannot read in a call that also carries ComfyUI's own reference latents` | 편집 / 레퍼런스 조건을 빼세요. |
| `the model already carried a SnapRef Moss node` | 노드를 두 개 이었습니다. 뒤의 것만 적용됩니다. 한 노드에 그림을 모으세요. |

## 개발자용

```
python -m pytest tests            # 작은 가짜 MOSS 모델로 도는 CPU 시험
python tests/mutation_check.py    # 런타임을 14가지로 망가뜨려 시험이 전부 잡아내는지 확인
python tools/convert_adapter.py in.safetensors out.safetensors                 # float32 내보내기 -> bf16 배포 파일
python tools/convert_adapter.py in.safetensors out_fp8.safetensors --dtype fp8  # -> FP8 (행마다 배율)
python tools/make_workflows.py    # PRE1 워크플로우 두 개 다시 만들기
```

읽기 코드는 `core/`에 있고, 실행될 때만 ComfyUI를 가져옵니다. `tests/test_parity_training_code.py`는 학습에 쓴
코드가 옆에 있을 때 그것과 출력을 비교합니다.

## 라이선스

Apache-2.0입니다([LICENSE](LICENSE)). 어댑터 가중치도 같은 라이선스로 배포합니다.
MOSS-Image와 isnetis도 Apache-2.0이며 따로 내려받습니다.
