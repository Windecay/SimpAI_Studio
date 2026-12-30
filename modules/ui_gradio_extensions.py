# based on https://github.com/AUTOMATIC1111/stable-diffusion-webui/blob/v1.6.0/modules/ui_gradio_extensions.py

import json
import os
import gradio as gr
import args_manager
import modules.config
import modules.prompt_actions
import modules.sdxl_styles

from modules.localization import localization_js
from modules.tag_text_storage import atomic_write_bytes
from ui.assets import reload_template_assets
from gradio.route_utils import API_PREFIX


modules_path = os.path.dirname(os.path.realpath(__file__))
script_path = os.path.dirname(modules_path)


def _resolve_webpath_path(fn):
    resolved_path = fn
    if not os.path.isabs(resolved_path):
        resolved_path = os.path.join(script_path, fn)
    return os.path.abspath(resolved_path)


def _path_exists_for_webpath(fn):
    try:
        return os.path.exists(_resolve_webpath_path(fn))
    except OSError:
        return False


def webpath(fn):
    resolved_path = _resolve_webpath_path(fn)

    if resolved_path.startswith(script_path):
        web_path = os.path.relpath(resolved_path, script_path).replace('\\', '/')
    else:
        web_path = resolved_path.replace('\\', '/')

    try:
        mtime = os.path.getmtime(resolved_path)
    except OSError:
        mtime = 0

    root = args_manager.args.webroot.rstrip('/')
    return f'{root}{API_PREFIX}/file={web_path}?{mtime}&v=layerforge_patch_63'


def ensure_tag_cart_custom_tags_path():
    user_tags_dir = os.path.join(modules.config.path_userhome, 'tags')
    user_custom_tags = os.path.join(user_tags_dir, 'custom_tags.csv')
    legacy_custom_tags = os.path.join(script_path, 'tags', 'custom_tags.csv')

    os.makedirs(user_tags_dir, exist_ok=True)

    if not os.path.exists(user_custom_tags):
        content = b''
        if os.path.exists(legacy_custom_tags) and os.path.getsize(legacy_custom_tags) > 0:
            with open(legacy_custom_tags, 'rb') as src:
                content = src.read()
        atomic_write_bytes(user_custom_tags, content)

    return os.path.abspath(user_custom_tags)

def load_tips_text():
    # Temporarily disabled after the Gradio 6 refactor; keep the hook so it can be restored later.
    return ''

    tips_path = os.path.join(script_path, 'tips.txt')
    tips_text = ''
    if os.path.exists(tips_path):
        try:
            with open(tips_path, encoding='utf-8') as f:
                tips_text = f.readlines()
            tips_text = [line.strip() for line in tips_text if line.strip()]
            tips_text = ','.join([f'"{line}"' for line in tips_text])
        except Exception as e:
            logger.info(str(e))
            logger.info(f'Failed to load tips file {tips_path}')
    return f'let tips = [{tips_text}];'


def style_catalog_js():
    legal_names = list(modules.sdxl_styles.legal_style_names)
    default_names = list(getattr(modules.config, "default_styles", []) or [])
    sorted_names = []
    ordered_names = []

    try:
        sorted_styles_path = os.path.join(script_path, "sorted_styles.json")
        if os.path.exists(sorted_styles_path):
            with open(sorted_styles_path, "rt", encoding="utf-8") as fp:
                sorted_names = [name for name in json.load(fp) if name in legal_names]
    except Exception:
        sorted_names = []

    for name in default_names + sorted_names + legal_names:
        if name in legal_names and name not in ordered_names:
            ordered_names.append(name)

    entries = []
    for name in ordered_names:
        data = modules.sdxl_styles.get_style_config(name)
        entries.append({
            "name": data.get("name") or name,
            "prompt": data.get("prompt") or "",
            "negative_prompt": data.get("negative_prompt") or "",
        })

    payload = json.dumps({
        "names": ordered_names,
        "entries": entries,
    }, ensure_ascii=False).replace("</", "<\\/")
    return f"window.SimpAIStyleCatalog = {payload};"


def style_transfer_catalog_js():
    styles_dir = os.path.join(script_path, "enhanced", "style_transfer_assets")
    styles_json_path = os.path.join(styles_dir, "styles.json")
    images_dir = os.path.join(styles_dir, "images")
    entries = []

    try:
        with open(styles_json_path, "rt", encoding="utf-8") as fp:
            raw_items = json.load(fp)
    except Exception:
        raw_items = []

    if isinstance(raw_items, list):
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            preview = str(item.get("preview") or "").strip()
            if not name or not preview:
                continue
            preview_path = os.path.abspath(os.path.join(images_dir, preview))
            if not os.path.isfile(preview_path):
                continue
            entries.append({
                "name": name,
                "description": str(item.get("description") or ""),
                "prompt": str(item.get("prompt") or ""),
                "negative": str(item.get("negative") or ""),
                "preview": preview,
                "preview_url": webpath(preview_path),
            })

    payload = json.dumps({
        "items": entries,
    }, ensure_ascii=False).replace("</", "<\\/")
    return f"window.SimpAIStyleTransferCatalog = {payload};"


def prompt_action_catalog_js():
    payload = json.dumps(
        {"items": modules.prompt_actions.prompt_action_catalog()},
        ensure_ascii=False,
    ).replace("</", "<\\/")
    return f"window.SimpAIPromptActionCatalog = {payload};"

def javascript_html():
    simpleai_i18n_js_path = webpath('javascript/simpleai_i18n.js')
    studio_help_content_path = webpath('javascript/studio_help_content.js')
    studio_help_path = webpath('javascript/studio_help.js')
    agent_connection_path = webpath('javascript/agent_connection.js')
    video_region_selector_js_path = webpath('javascript/video_region_selector.js')
    face_track_editor_js_path = webpath('javascript/face_track_editor.js')
    studio_performance_js_path = webpath('javascript/studio_performance.js')
    script_js_path = webpath('javascript/script.js')
    describe_results_js_path = webpath('javascript/describe_results.js')
    model_browser_js_path = webpath('javascript/model_browser.js')
    context_menus_js_path = webpath('javascript/contextMenus.js')
    localization_js_path = webpath('javascript/localization.js')
    gradio_media_replacement_js_path = webpath('javascript/gradio_media_replacement.js')
    welcome_media_js_path = webpath('javascript/welcome_media.js')
    metadata_media_input_js_path = webpath('javascript/metadata_media_input.js')
    scene_director_js_path = webpath('javascript/scene_director.js')
    scene_director_h3_js_path = webpath('javascript/scene_director_h3.js')
    zoom_js_path = webpath('javascript/zoom.js')
    edit_attention_js_path = webpath('javascript/edit-attention.js')
    viewer_js_path = webpath('javascript/viewer.js')
    image_viewer_js_path = webpath('javascript/imageviewer.js')
    topbar_js_path = webpath('javascript/topbar.js')
    advanced_column_drawer_js_path = webpath('javascript/advanced_column_drawer.js')
    mobile_generation_bar_js_path = webpath('javascript/mobile_generation_bar.js')
    canvg_min_js_path = webpath('javascript/umd.min.js')
    workspace_recovery_path = webpath('javascript/workspace_recovery.js')
    status_monitor_path = webpath('javascript/status_monitor.js') 
    console_overlay_path = webpath('javascript/console_overlay.js')
    infinite_canvas_workbench_css_path = webpath('css/infinite_canvas_workbench.css')
    tag_cart_css_path = webpath('css/tag_cart.css')
    canvas_workbench_utils_path = webpath('javascript/canvas_workbench/utils.js')
    canvas_workbench_api_path = webpath('javascript/canvas_workbench/api.js')
    vlm_file_workspace_path = webpath('javascript/vlm_file_workspace.js')
    describe_vlm_chat_path = webpath('javascript/describe_vlm_chat.js')
    vlm_story_packs_path = webpath('javascript/vlm_story_packs.js')
    vlm_story_packs_css_path = webpath('css/vlm_story_packs.css')
    chat_markdown_path = webpath('javascript/vendor/markdown-it/markdown-it-15.0.2.min.js')
    chat_rich_text_path = webpath('javascript/chat_rich_text.js')
    chat_documents_path = webpath('javascript/chat_documents.js')
    chat_documents_css_path = webpath('css/chat_documents.css')
    webui_danbooru_autocomplete_path = webpath('javascript/webui_danbooru_autocomplete.js')
    scene_prompt_recommendations_path = webpath('javascript/scene_prompt_recommendations.js')
    prompt_actions_path = webpath('javascript/prompt_actions.js')
    regional_json_prompt_path = webpath('javascript/regional_json_prompt.js')
    comic_lettering_path = webpath('javascript/comic_lettering.js')
    ideogram46_json_prompt_path = webpath('javascript/ideogram46_json_prompt.js')
    regional_camera_path = webpath('javascript/regional_prompt_camera.js')
    regional_json_prompt_css_path = webpath('css/regional_json_prompt.css')
    comic_lettering_css_path = webpath('css/comic_lettering.css')
    visual_prompt_editor_path = webpath('javascript/visual_prompt_editor.js')
    visual_prompt_editor_css_path = webpath('css/visual_prompt_editor.css')
    pose_studio_editor_path = webpath('javascript/pose_studio_editor.js')
    gaussian_studio_editor_path = webpath('javascript/gaussian_studio_editor.js')
    liveportrait_expression_editor_path = webpath('javascript/liveportrait_expression_editor.js')
    ltx_guide_editor_path = webpath('javascript/ltx_guide_editor.js')
    minimax_h3_storyboard_editor_path = webpath('javascript/minimax_h3_storyboard_editor.js')
    tag_cart_path = webpath('javascript/tag_cart.js') 
    tailwindcss_path = webpath('javascript/tailwindcss_3.4.16.js') 
    papaparse_path = webpath('javascript/papaparse.min_5.4.1.js') 
    sortable_path = webpath('javascript/sortable.min_1.15.2f.js') 
    layerforge_js_path = webpath('javascript/layerforge_integration.js')
    custom_sketch_editor_path = webpath('javascript/custom_sketch_editor.js')
    samples_path = webpath(os.path.abspath('./sdxl_styles/samples/fooocus_v2.jpg'))
    preset_samples_path = webpath(os.path.abspath('./presets/samples/default.jpg'))
    model_path = webpath(modules.config.get_path_models_root())
    custom_tags_path = webpath(ensure_tag_cart_custom_tags_path())
    def model_meta_paths(catalog_name, fallback_paths=None):
        raw_paths = []
        try:
            raw_paths = list((modules.config.model_cata_map or {}).get(catalog_name) or [])
        except Exception:
            raw_paths = []
        if not raw_paths:
            raw_paths = list(fallback_paths or [])
        result = []
        for path in raw_paths:
            if path and _path_exists_for_webpath(path):
                url = webpath(path)
                if url not in result:
                    result.append(url)
        return result

    checkpoints_paths = model_meta_paths('checkpoints', modules.config.paths_checkpoints)
    lora_paths = model_meta_paths('loras', modules.config.paths_loras)
    upscale_model_paths = model_meta_paths('upscale_models', getattr(modules.config, 'paths_upscale_models', []))
    lazy_assets = {
        'groups': {
            'modelBrowser': {
                'js': [
                    model_browser_js_path,
                ],
            },
            'describeVlmChat': {
                'css': [chat_documents_css_path, vlm_story_packs_css_path],
                'js': [
                    chat_markdown_path,
                    chat_rich_text_path,
                    chat_documents_path,
                    vlm_story_packs_path,
                    vlm_file_workspace_path,
                    describe_vlm_chat_path,
                ],
            },
            'poseStudio': {
                'css': [
                    infinite_canvas_workbench_css_path,
                ],
                'js': [
                    pose_studio_editor_path,
                ],
            },
            'gaussianStudio': {
                'css': [
                    infinite_canvas_workbench_css_path,
                ],
                'js': [
                    gaussian_studio_editor_path,
                ],
            },
            'livePortraitExpression': {
                'css': [
                    infinite_canvas_workbench_css_path,
                ],
                'js': [
                    liveportrait_expression_editor_path,
                ],
            },
            'ltxGuideEditor': {
                'css': [
                    infinite_canvas_workbench_css_path,
                ],
                'js': [
                    ltx_guide_editor_path,
                ],
            },
            'h3StoryboardEditor': {
                'css': [
                    infinite_canvas_workbench_css_path,
                ],
                'js': [
                    minimax_h3_storyboard_editor_path,
                ],
            },
            'tagCart': {
                'css': [
                    tag_cart_css_path,
                ],
                'js': [
                    papaparse_path,
                    sortable_path,
                    tag_cart_path,
                ],
            },
            'layerForge': {
                'js': [
                    canvg_min_js_path,
                    layerforge_js_path,
                ],
            },
            'customSketch': {
                'js': [
                    custom_sketch_editor_path,
                ],
            },
        },
    }
    lazy_assets_json = json.dumps(lazy_assets, ensure_ascii=False).replace("</", "<\\/")

    head = f'<script type="text/javascript">{localization_js(args_manager.args.language)}</script>\n'
    head += f'<script type="text/javascript">{load_tips_text()}</script>\n'
    head += f'<script type="text/javascript">{style_catalog_js()}</script>\n'
    head += f'<script type="text/javascript">{style_transfer_catalog_js()}</script>\n'
    head += f'<script type="text/javascript">{prompt_action_catalog_js()}</script>\n'
    head += f'<script type="text/javascript">window.SimpAIDefaultEnhanceMaskModel={json.dumps(modules.config.default_enhance_inpaint_mask_model)};</script>\n'
    head += f'<script type="text/javascript" src="{simpleai_i18n_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{face_track_editor_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{video_region_selector_js_path}"></script>\n'
    from ui.studio_performance import studio_performance_frontend_config
    studio_performance_config = studio_performance_frontend_config()
    if studio_performance_config is not None:
        config_json = json.dumps(studio_performance_config, ensure_ascii=False).replace("</", "<\\/")
        head += f'<script type="text/javascript">window.SimpAIStudioPerformanceConfig={config_json};</script>\n'
        head += f'<script type="text/javascript" src="{studio_performance_js_path}"></script>\n'
    head += f'<script type="text/javascript">window.SimpAILazyAssets={lazy_assets_json};</script>\n'
    head += f'<link rel="stylesheet" href="{webpath("css/lora_stack.css")}">\n'
    head += f'<script type="text/javascript" src="{webpath("javascript/lora_stack.js")}"></script>\n'
    head += f'<script type="text/javascript" src="{script_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{describe_results_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{studio_help_content_path}"></script>\n'
    head += f'<script type="text/javascript" src="{studio_help_path}"></script>\n'
    head += f'<script type="text/javascript" src="{agent_connection_path}"></script>\n'
    head += f'<script defer src="{webpath("javascript/vlm_model_picker.js")}"></script>\n'
    head += f'<script type="text/javascript" src="{context_menus_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{localization_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{gradio_media_replacement_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{welcome_media_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{metadata_media_input_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{webpath("javascript/minimax_h3_guides.js")}"></script>\n'
    head += f'<script type="text/javascript" src="{scene_director_h3_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{scene_director_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{zoom_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{edit_attention_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{viewer_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{image_viewer_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{topbar_js_path}"></script>\n'
    head += f'<script defer src="{webpath("javascript/studio_mesh_viewer.js")}"></script>\n'
    head += f'<script defer src="{webpath("javascript/studio_file_browser.js")}"></script>\n'
    head += f'<script type="text/javascript" src="{webpath("javascript/studio_audio_waveform.js")}"></script>\n'
    head += f'<script type="text/javascript" src="{advanced_column_drawer_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{mobile_generation_bar_js_path}"></script>\n'
    head += f'<script type="text/javascript" src="{canvas_workbench_utils_path}"></script>\n'
    head += f'<script type="text/javascript" src="{canvas_workbench_api_path}"></script>\n'
    head += f'<script type="text/javascript" src="{workspace_recovery_path}"></script>\n'
    head += f'<script type="text/javascript" src="{status_monitor_path}"></script>\n'
    head += f'<script type="text/javascript" src="{console_overlay_path}"></script>\n'
    head += f'<script type="text/javascript" src="{webui_danbooru_autocomplete_path}"></script>\n'
    head += f'<script type="text/javascript" src="{scene_prompt_recommendations_path}"></script>\n'
    head += f'<script type="text/javascript" src="{prompt_actions_path}"></script>\n'
    head += f'<link rel="stylesheet" href="{regional_json_prompt_css_path}">\n'
    head += f'<link rel="stylesheet" href="{comic_lettering_css_path}">\n'
    head += f'<script type="text/javascript" src="{regional_camera_path}"></script>\n'
    head += f'<script type="text/javascript" src="{regional_json_prompt_path}"></script>\n'
    head += f'<script type="text/javascript" src="{comic_lettering_path}"></script>\n'
    head += f'<script type="text/javascript" src="{ideogram46_json_prompt_path}"></script>\n'
    head += f'<link rel="stylesheet" href="{visual_prompt_editor_css_path}">\n'
    head += f'<script type="text/javascript" src="{visual_prompt_editor_path}"></script>\n'
    head += f'<meta name="samples-path" content="{samples_path}">\n'
    head += f'<meta name="preset-samples-path" content="{preset_samples_path}">\n'
    head += f'<meta name="model-path" content="{model_path}">\n'
    head += f'<meta name="tag-cart-custom-tags-path" content="{custom_tags_path}">\n'
    head += f'<meta name="checkpoints-paths" content="{",".join(checkpoints_paths)}">\n'
    head += f'<meta name="loras-paths" content="{",".join(lora_paths)}">\n'
    head += f'<meta name="upscale_models-paths" content="{",".join(upscale_model_paths)}">\n'

    theme = args_manager.args.theme if args_manager.args.theme else "light"
    head += f'<script type="text/javascript">set_theme(\"{theme}\");</script>\n'

    return head


def css_html():
    style_css_path = webpath('css/style.css')
    studio_help_css_path = webpath('css/studio_help.css')
    video_region_selector_css_path = webpath('css/video_region_selector.css')
    font_awesome_path = webpath('css/fa_all.min_6.5.2.css')
    font_awesome_fix_path = webpath('css/font_awesome_fix.css')
    head = f'<link rel="stylesheet" property="stylesheet" href="{style_css_path}">\n'
    head += f'<link rel="stylesheet" property="stylesheet" href="{studio_help_css_path}">\n'
    head += f'<link rel="stylesheet" property="stylesheet" href="{video_region_selector_css_path}">\n'
    head += f'<link rel="stylesheet" property="stylesheet" href="{font_awesome_path}">\n'
    head += f'<link rel="stylesheet" property="stylesheet" href="{font_awesome_fix_path}">\n'
    head += f'<link rel="stylesheet" href="{webpath("css/studio_mesh_viewer.css")}">\n'
    head += f'<link rel="stylesheet" href="{webpath("css/vlm_model_picker.css")}">\n'
    head += f'<link rel="stylesheet" href="{webpath("css/studio_audio_waveform.css")}">\n'
    head += f'<link rel="stylesheet" href="{webpath("css/minimax_h3_guides.css")}">\n'
    return head


def reload_javascript():
    reload_template_assets(javascript_html=javascript_html, css_html=css_html)
