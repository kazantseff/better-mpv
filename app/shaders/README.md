# Bundled GLSL shaders

Each shader contains its upstream MIT license and copyright notice.

- [Anime4K Restore CNN L and Soft L](https://github.com/bloc97/Anime4K/tree/7684e9586f8dcc738af08a1cdceb024cc184f426/glsl/Restore) are standalone restoration passes.
- [ArtCNN C4F32](https://github.com/Artoriuz/ArtCNN/blob/d842d656518df4c78062c4411b116264aeff243c/GLSL/ArtCNN_C4F32.glsl) uses the fragment shader version. The newer compute version took over 100 seconds to compile on a Windows Direct3D 11 test system. The original fragment version exceeded the Direct3D 11 constant buffer limit during the final convolution. Here Conv2D-6 accumulates four input pairs per pass, storing the intermediate sum in `artcnn_partial`. All weights, the order of addition and the scale condition are unchanged. The extra texture write can introduce rounding.

When updating, run the real picture test described in the [Windows guide](../../docs/README.md#picture). Check the final depth-to-space pass and the render log. mpv can accept a shader path even if the driver later rejects a pass.
