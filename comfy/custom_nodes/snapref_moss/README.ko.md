# SnapRef Moss (ComfyUI 노드)

**MOSS-Image**에서 캐릭터 그림 한 장에서 네 장으로 그 캐릭터를 그립니다. 프롬프트에는 장면만 씁니다.
LoRA 학습도, 그림 설명(캡션)도 필요 없습니다.

## 설치

1. 이 폴더를 `ComfyUI/custom_nodes/`에 넣습니다(복제하거나 복사). **이 폴더 자체가 노드입니다.** 안쪽 폴더를
   따로 꺼낼 필요가 없습니다.
2. 어댑터 파일(`.safetensors`)을 `ComfyUI/models/snapref_moss/`에 넣습니다. 이 폴더는 노드를 넣고 ComfyUI를 처음
   켤 때 만들어집니다. 파일 이름에 `snapref`와 `moss`가 들어 있으면 `models/loras/`에 둬도 됩니다.
3. ComfyUI를 다시 켭니다.

그 밖에 설치할 것은 없습니다. 선택 사항으로, ComfyUI의 파이썬에 `pip install onnxruntime`을 해 두면 투명 배경이
아닌 그림의 배경을 지워 줍니다([배경](#배경) 참고).

ComfyUI 0.43.0 이상이 필요합니다(0.42.x에도 MOSS-Image는 있지만 이 노드가 쓰는 참조 기능이 없습니다). ComfyUI 0.43.0에서 시험했고, 이 노드가 기대는
`comfy/ldm/moss_image/model.py`는 0.47.0까지 바뀌지 않았습니다.

## 바로 쓰기

`workflows/snapref_moss.json`을 열거나, MOSS-Image 모델과 샘플러 사이에 **SnapRef Moss** 노드를 넣습니다.

1. 캐릭터 그림을 노드 위에 끌어다 놓습니다(카드를 눌러 고르거나 붙여 넣어도 됩니다).
2. 프롬프트에는 **장면**을 씁니다: 자세, 장소, 구도. 캐릭터 생김새는 쓰지 않습니다.
3. 실행합니다.

어댑터는 28스텝, CFG 4, euler / simple, 1024 x 1024, 그리고 네거티브 쪽에 블록 22 건너뛰기 가이던스
(`SkipLayerGuidanceDiTSimple`, `single_layers` = `22`)로 평가했습니다. 예제 워크플로가 이 설정 그대로입니다.

## 노드 두 개

| | SnapRef Moss | SnapRef Moss (Advanced) |
|---|---|---|
| 그림 | 노드 안에서 고름: 클릭, 끌어다 놓기, 붙여 넣기 | `IMAGE` 입력, `MASK`는 선택 |
| Strength, Fidelity, Weight | 있음 | 있음 |
| 배경 | 자동 | `auto` / `remove` / `keep` |

두 노드는 같은 방식으로 읽고, 픽셀이 같으면 그림도 같습니다. 기본 노드는 학습 때와 같은 방식으로 파일을
읽습니다. ComfyUI의 Load Image는 JPEG와 WebP를 조금 다르게 풀기 때문에, 같은 파일이라도 Advanced 노드로 넣으면
결과가 조금 달라집니다(더 나빠지는 것은 아닙니다). PNG는 어느 쪽이든 같습니다.

| 입력 | 눈금 | 하는 일 |
|---|---|---|
| **Strength** | 선형, 0~2, **1 = 학습한 그대로** | 그림을 얼마나 세게 읽는지. 0이면 노드가 없는 것과 정확히 같습니다. |
| **Fidelity** | 0~1, **1 = 학습한 그대로** | 1이면 그림의 세부까지 지킵니다. 낮추면 프롬프트가 더 많이 바꿉니다. |
| **Weight** (그림마다) | 선형, 0~2 | 이 그림이 *다른 그림들에 견주어* 얼마나 반영되는지. 0이면 무시합니다. |

눈금은 어디서나 하나입니다. 두 노드 모두 1이 학습한 동작이고 0이 꺼짐입니다.

**Weight는 상대값입니다.** 여러 그림이 읽기 한 번을 나눠 갖고, Weight가 그 몫을 정합니다. `1 : 0.25`면 첫 그림을
주로 읽습니다. 전체 세기는 Strength가 정하므로 그림이 한 장일 때 Weight는 아무것도 바꾸지 않습니다. 그때는
Strength를 쓰세요.

## 이렇게 하세요

**옷을 바꾸려면.** 기본으로는 그림의 옷이 그대로 따라옵니다. 프롬프트에 새 옷을 쓰고 Fidelity를 0.5~0.75로
낮춥니다. 0 가까이 내리면 캐릭터 자체가 흐트러집니다(머리, 귀, 얼굴이 달라짐).

**한 캐릭터의 그림 여러 장.** 얼굴 확대 그림과 전신 그림을 같이 넣으면 한 장만 넣을 때보다 낫습니다. 얼굴은
확대 그림에서, 몸과 옷은 전신 그림에서 옵니다. 그림은 한 장씩 따로 인코딩합니다.

**서로 다른 캐릭터 두 명**은 한 노드에서 지원하지 않습니다. 두 명을 쓰는 프롬프트에서도 한 사람으로 섞입니다.
따로 생성하세요.

**그림의 일부만 읽으려면.** Advanced 노드에 Load Image의 `MASK`를 연결합니다. 마스크 편집기에서 칠한 부분은
읽지 않습니다.

**LoRA와 같이.** 노드 앞이든 뒤든 됩니다. 레퍼런스는 실제로 샘플링할 모델로 인코딩하고, LoRA가 바뀌면 다시
인코딩합니다.

## 배경

어댑터는 레퍼런스 그림에서 배경이 아니라 캐릭터를 읽도록 학습했습니다.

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
- **두 캐릭터**는 섞입니다(위 참고).
- ComfyUI 자체의 레퍼런스 latent(편집 모델용 조건)와 한 샘플러에서 같이 쓸 수 없습니다.
- 시험하지 않은 환경: Apple MPS, Intel XPU, `torch.compile`. Anima 노드가 이 환경에서 깨졌던 두 원인(장치 위의
  float64 연산, 어텐션 마스크의 `-inf`)은 코드에서 피했지만, 실제로 돌려 본 사람은 아직 없습니다.

## 어떤 파일을 쓸까

| 파일 | 크기 | 그림 |
|---|---|---|
| bf16 | 약 363 MB | 기준. 어댑터를 평가한 그대로입니다 |
| FP8 | 약 190 MB | 조금 다릅니다(가중치를 하나하나 반올림). 캐릭터는 같습니다 |

FP8은 디스크와 내려받는 양만 줄입니다. 노드가 파일을 읽을 때 bf16으로 되돌리므로, 샘플링 중의 메모리와 속도는
둘이 같습니다.

## 메모리와 속도

- 어댑터는 GPU에서 약 0.36 GB를 한 번만 씁니다. 노드가 몇 개든 같습니다.
- 그림의 키와 값은 그림 한 장에 0.3~1.0 GB입니다(그림에서 캐릭터가 차지하는 넓이에 따라). 한 벌만 두고, 같은
  그림이면 다음 생성에서 다시 인코딩하지 않습니다. 인코딩은 1초가 안 걸립니다.
- 둘 다 ComfyUI의 "모델 언로드"와 함께 비워집니다.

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
python tools/make_workflows.py    # workflows/ 다시 쓰기
```

읽기 코드는 `core/`에 있고, 실행될 때만 ComfyUI를 가져옵니다. `tests/test_parity_training_code.py`는 학습에 쓴
코드가 옆에 있을 때 그것과 출력을 비교합니다.

## 라이선스

Apache-2.0입니다([LICENSE](LICENSE)). 어댑터 가중치도 같은 라이선스로 배포합니다.
MOSS-Image와 isnetis도 Apache-2.0이며 따로 내려받습니다.
