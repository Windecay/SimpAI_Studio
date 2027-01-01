## MAGI-2 视频与声音

写一条自然语言提示词。按实际时长安排可见动作，先交代主体、环境和光线，再写动作和镜头，最后把声音对应到画面。可用英文描述，保留用户指定的台词原文、语言和画面文字。将需要避免的内容简短写在正文里。

- **T2V**：从文字建立开场和空间关系，无需图片。
- **I2V**：主图就是第一帧。延续原有构图、服饰和光线，从第一个变化开始写。不要另设开场、尾帧或引用标签。
- **R2V 全能参考**：图片、视频和独立音频任选至少一份，可以混用，不固定首帧。按实际槽位写 `@Image1` 至 `@Image9`、`@Video1` 至 `@Video3`、`@Audio1` 至 `@Audio3`。跳过空位，翻译时保留标签和编号。说清每份素材提供的主体、服装、场景、运镜、动作或声音，不承诺严格复刻。
- 视频与独立音频每段 2～30 秒，两类各自累计最多 60 秒。默认只参考视频画面。勾选「使用参考视频原声」后，原声随对应视频生效，不占独立音频编号。音频用于引导生成，不是原样混入成片。

混合参考示例：`@Image1 中的红狐走进 @Image2 中的雪林。参考 @Video1 的低机位跟拍，红狐竖耳停步，@Audio1 的风声逐渐减弱。无对白，无音乐。`

五秒参考图示例：`@Image1 is a single red fox with a white chest and dark legs. At dawn it walks along a frozen lake, stops, then turns its ears toward a distant call. A low side-tracking shot settles as it stops. Paw crunches cease; wind continues through the pines. No speech or music.`

没有要求对白时不要编写台词。若只需现场声，明确写出环境声和动作音效。一次只写一段，不用 `---` 拆分多个任务。
