# 스켈레톤 병합 (`skeleton_merge-for-blender`) 사용 가이드

**스켈레톤 병합** 애드온의 기능별 상세 가이드입니다. 하려는 작업에 맞는 문서를 선택해 확인하세요.

---

## 상황별 가이드 바로가기

| 하려는 작업 | 문서 |
|---|---|
| 일반 모드/원본 캐릭터의 상·하체 합치기, 외부 전신 모델 이식 | **[1. 신규 병합 가이드 (`new-merge.md`)](new-merge.md)** |
| 이미 스켈레톤 병합된 모드 수정, 새 의상 파츠 추가, 재주입 | **[2. 병합 수정 가이드 (`edit-merge.md`)](edit-merge.md)** |
| 병합 모드의 파츠/의상을 일반 모드로 빼내기 (원본 본 복원) | **[3. 일반 복원 가이드 (`unmerge.md`)](unmerge.md)** |
| 앵커 본 자동 추정, 주입 설정·제거, 업데이터, 문제 해결 (FAQ) | **[4. 고급 기능 & 트러블슈팅 (`advanced-and-faq.md`)](advanced-and-faq.md)** |

---

## 기본 개념

ZZMI(젠레스 존 제로) 캐릭터는 보통 **상체(`Body` / `Upper`)**와 **하체(`Legs` / `Lower`)**가 서로 다른 본 번호 체계(`0~N-1`)를 사용합니다.
이 애드온은 여러 파츠의 뼈대를 하나의 연속된 번호 체계(예: `Body 0~84` + `Legs 85~150` = 총 `0~150`)로 통합해 블렌더에서 자유롭게 편집·합치기·웨이트 전송을 할 수 있게 해줍니다.

- **위치**: 3D 뷰포트 우측 N-Panel(`N` 키) → **`스켈레톤 병합`** 탭
- **역할 분리**: 모델 임포트/익스포트는 **`XXMI Tools`**, 본 번호 변환과 HLSL/INI 후처리 주입은 **`스켈레톤 병합`**이 담당합니다.

---

## `모드 폴더 열기` 자동 인식 형식

- `skeleton_merge.json` ([역립 도우미 `export_vb-helper-for-blender`](https://github.com/DPN-dpn/export_vb-helper-for-blender) 출력)
- 자체 병합 INI (`; SKELETON_MERGE_META = ...`)
- 외부 병합 INI (`LLMEXT_MERGE_BONES.hlsl` 등)
- 일반 XXMI 모드 `.ini`
- 원본 캐릭터 에셋 덤프의 `hash.json`
