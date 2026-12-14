"use strict";
importScripts("/story_codec.js");
self.onmessage = async ({data}) => {
    try {
        const codec = self.SimpAIStoryCodec;
        if (data.export) {
            const story = data.export;
            const packed = story.roleplay_branches.length || story.messages.length > 80 ? codec.pack(story) : story;
            return self.postMessage({file:new Blob([JSON.stringify(packed)], {type:"application/json"})});
        }
        const raw = JSON.parse((await data.file.text()).replace(/^\uFEFF/, ""));
        if (raw?.schema === "simpai.vlm_roleplay.story_pack") return self.postMessage({pack:raw});
        const story = codec.expand(raw);
        let bytes = 0;
        const expand = (item, variant = false) => {
            const row = {...item};
            for (const key of ["roleplay_session_before", "roleplay_session_after"]) {
                if (codec.isRef(row[key])) row[key] = codec.resolve(row[key]);
            }
            if (row.variants?.length) {
                if (variant) throw new Error();
                row.variants = row.variants.map(v => expand(v, true));
            }
            if (!variant) bytes += JSON.stringify(row).length;
            if (bytes > 64 * 1024 * 1024) throw new Error();
            return row;
        };
        for (const route of [story, ...(story.roleplay_branches || [])]) {
            route.messages = route.messages.map(row => expand(row));
        }
        self.postMessage({story});
    } catch { self.postMessage({invalid:true}); }
};
