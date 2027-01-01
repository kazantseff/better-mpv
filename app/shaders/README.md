# GLSL shaders installed by setup

All modes of `setup.bat` run [shader_assets.py](../shader_assets.py). The installer downloads missing or mismatched files into this directory. It verifies the SHA-256 digest of each pinned source and the patched ArtCNN output before replacing any file. These local GLSL files are ignored by Git. Keep personal shaders elsewhere.

- [Anime4K Restore CNN L and Soft L](https://github.com/bloc97/Anime4K/tree/7684e9586f8dcc738af08a1cdceb024cc184f426/glsl/Restore) are standalone restoration passes.
- [ArtCNN C4F32](https://github.com/Artoriuz/ArtCNN/blob/d842d656518df4c78062c4411b116264aeff243c/GLSL/ArtCNN_C4F32.glsl) uses the fragment shader version. The newer compute version took over 100 seconds to compile on a Windows Direct3D 11 test system. The original fragment version exceeded the Direct3D 11 constant buffer limit during the final convolution. Here Conv2D-6 accumulates four input pairs per pass, storing the intermediate sum in `artcnn_partial`. All weights, the order of addition and the scale condition are unchanged. The extra texture write can introduce rounding.

When updating, review the upstream changes and update the commit and digests together. Run setup and the shader rendering test described in the [Windows guide](../../docs/README.md#shaders). Check the final depth-to-space pass and the render log. mpv can accept a shader path even if the driver later rejects a pass.

## MIT license

The downloaded files retain their original notices.

Anime4K — Copyright (c) 2019-2021 bloc97. All rights reserved.

ArtCNN — Copyright (c) 2024 Joao Chrisostomo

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
