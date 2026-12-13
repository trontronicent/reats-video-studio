# Third party notices

Reat's Video Studio is licensed under the Apache License 2.0 (`LICENSE`, `NOTICE`). A few files rebuild the network
architecture of published models so that their weights load without the original packages. This file lists where that
code comes from and the license that applies to it.

| File | Ported from | License |
|---|---|---|
| `gfpgan_clean.py` | [GFPGAN](https://github.com/TencentARC/GFPGAN) (GFPGANv1Clean), with parts from [BasicSR](https://github.com/XPixelGroup/BasicSR) and [stylegan2-pytorch](https://github.com/rosinality/stylegan2-pytorch) | Apache 2.0, MIT |
| `upscaler_clean.py` | [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) (RRDBNet, SRVGGNetCompact), [BasicSR](https://github.com/XPixelGroup/BasicSR) | BSD 3-Clause, Apache 2.0 |
| `faceswap_engine.py` | the [InsightFace](https://github.com/deepinsight/insightface) python package (SCRFD decoding, face alignment, INSwapper use) | MIT |
| `codeformer_clean.py` | [CodeFormer](https://github.com/sczhou/CodeFormer) | **S-Lab License 1.0, non-commercial only** |

`gfpgan_clean.py` follows the "clean" GFPGAN architecture, which does without the custom CUDA operators of the official
StyleGAN2 (NVIDIA Source Code License). None of that NVIDIA code is included, and neither is the DFDNet code
(CC BY-NC-SA 4.0) that the GFPGAN repository also lists as a third-party component.

**Exception:** `codeformer_clean.py` is not covered by the Apache License of this project. It stays under the S-Lab
License 1.0 below, which allows use and redistribution for non-commercial purposes only. For commercial use, remove the
file and use GFPGAN for face restoration, or ask the CodeFormer authors for permission.

**Models and other programs** are not part of this product: the AI models (LTX-2.3, Gemma 3, FLUX.2 Klein, SeedVR2,
SDPose, InsightFace, GFPGAN, CodeFormer, Real-ESRGAN weights), ComfyUI, FFmpeg and the Python packages are downloaded
by the installer or found on the user's computer, and each stays under its own license. The installer shows origin and
license for every model.

## GFPGAN

GFPGAN is licensed under the Apache License Version 2.0 except for the third-party components listed in its license file.
Copyright (C) 2021 THL A29 Limited, a Tencent company. All rights reserved.
License text: see `LICENSE` in this project (Apache License 2.0, identical text).

## BasicSR

Copyright 2018-2022 BasicSR Authors. Licensed under the Apache License, Version 2.0.
License text: see `LICENSE` in this project (Apache License 2.0, identical text).

## stylegan2-pytorch

```
MIT License

Copyright (c) 2019 Kim Seonghyeon

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Real-ESRGAN

```
BSD 3-Clause License

Copyright (c) 2021, Xintao Wang
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products derived from
   this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## InsightFace (python package code)

The InsightFace library code is released under the MIT License. Its pretrained models are for non-commercial research
only; they are not part of this product.

```
MIT License

Copyright (c) InsightFace authors (deepinsight)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## CodeFormer

```
S-Lab License 1.0

Copyright 2022 S-Lab

Redistribution and use for non-commercial purpose in source and 
binary forms, with or without modification, are permitted provided 
that the following conditions are met:

1. Redistributions of source code must retain the above copyright 
   notice, this list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright 
   notice, this list of conditions and the following disclaimer in 
   the documentation and/or other materials provided with the 
   distribution.

3. Neither the name of the copyright holder nor the names of its 
   contributors may be used to endorse or promote products derived 
   from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS 
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT 
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR 
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT 
HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, 
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT 
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, 
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY 
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT 
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE 
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

In the event that redistribution and/or use for commercial purpose in 
source or binary forms, with or without modification is required, 
please contact the contributor(s) of the work.
```
