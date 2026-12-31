## MAGI-2 视频与声音

写一条自然语言提示词。按实际时长安排可见动作，先交代主体、环境和光线，再写动作和镜头，最后把声音对应到画面。可用英文描述，保留用户指定的台词原文、语言和画面文字。将需要避免的内容简短写在正文里。

- **T2V**：从文字建立开场和空间关系，无需图片。
- **I2V**：主图就是第一帧。延续原有构图、服饰和光线，从第一个变化开始写。不要另设开场、尾帧或引用标签。
- **R2V**：主图只作参考。Qwen 结合主图理解提示词，Wan 同时提供画面参考。可以用 `@Image1` 指代主图，并写明需要保留的外形、颜色和比例。不要承诺严格复刻。没有第二张图、参考视频或音频输入。

五秒参考图示例：`@Image1 is a single red fox with a white chest and dark legs. At dawn it walks along a frozen lake, stops, then turns its ears toward a distant call. A low side-tracking shot settles as it stops. Paw crunches cease; wind continues through the pines. No speech or music.`

没有要求对白时不要编写台词。若只需现场声，明确写出环境声和动作音效。一次只写一段，不用 `---` 拆分多个任务。
