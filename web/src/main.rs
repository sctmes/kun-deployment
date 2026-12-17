use wasm_bindgen::JsCast;
use leptos::prelude::*;

struct Site {
    id: &'static str,
    name: &'static str,
    nodes: &'static [(&'static str, &'static str)],
}

const SITES: &[Site] = &[Site {
    id: "ningfu-phase1",
    name: "宁福一期",
    nodes: &[
        ("server-01", "server-01（数据节点）"),
        ("server-02", "server-02（数据节点）"),
        ("manager", "manager（见证节点）"),
    ],
}];

// Set only when the pinned assembler supports this catalog and its asset is public.
const RELEASE: Option<(&str, &str)> = Some(("ffe67110d5544971a1a9a3649d54cbafe1b61488", "runtime-3.0.0-rc.1"));

fn command(release: Option<(&str, &str)>, site: &str, node: &str) -> Option<String> {
    let (rev, tag) = release?;
    if !SITES
        .iter()
        .any(|s| s.id == site && s.nodes.iter().any(|(id, _)| *id == node))
    {
        return None;
    }
    Some(format!(
        r#"nix --extra-experimental-features 'nix-command flakes' run --no-write-lock-file \
  'github:sctmes/kun-deployment/{rev}?dir=assembly' -- \
  {site} {node} \
  'https://github.com/sctmes/kun-deployment/releases/download/{tag}/kun-runtime-x86_64-linux.tar.zst' \
  "$PWD/{site}-{node}.tar.zst""#
    ))
}

#[component]
fn App() -> impl IntoView {
    let (site, set_site) = signal(String::new());
    let (node, set_node) = signal(String::new());
    let (feedback, set_feedback) = signal("");
    let cmd = move || command(RELEASE, &site.get(), &node.get());
    view! {
        <div class="command-panel">
            <label for="site">"站点"</label>
            <select id="site" on:change=move |ev| {
                set_site.set(event_target_value(&ev)); set_node.set(String::new()); set_feedback.set("");
            }>
                <option value="">"请选择站点"</option>
                {SITES.iter().map(|s| view! { <option value=s.id>{s.name}</option> }).collect_view()}
            </select>
            <label for="node">"机器"</label>
            <select id="node" disabled=move || site.get().is_empty()
                prop:value=move || node.get()
                on:change=move |ev| { set_node.set(event_target_value(&ev)); set_feedback.set(""); }>
                <option value="">"请选择机器"</option>
                {move || SITES.iter().find(|s| s.id == site.get()).into_iter()
                    .flat_map(|s| s.nodes.iter())
                    .map(|&(id, label)| view! { <option value=id>{label}</option> }).collect_view()}
            </select>
            {move || if RELEASE.is_none() {
                view! { <p role="status">"正式安装包尚未发布，暂不生成命令。"</p> }.into_any()
            } else if let Some(text) = cmd() {
                view! {
                    <label for="command">"制包命令"</label>
                    <textarea id="command" rows="6" readonly prop:value=text.clone()/>
                    <button type="button" on:click=move |_| {
                        let text = text.clone();
                        wasm_bindgen_futures::spawn_local(async move {
                            let ok = if let Some(window) = web_sys::window() {
                                wasm_bindgen_futures::JsFuture::from(window.navigator().clipboard().write_text(&text)).await.is_ok()
                            } else { false };
                            set_feedback.set(if ok { "已复制，去终端粘贴并回车。" } else { "复制失败，请手动选中命令复制。" });
                        });
                    }>"复制命令"</button>
                    <p role="status">{feedback}</p>
                }.into_any()
            } else {
                view! { <p>"选好站点和机器后，这里会显示可复制的命令。"</p> }.into_any()
            }}
        </div>
    }
}

fn main() {
    let target = web_sys::window().unwrap().document().unwrap().get_element_by_id("selector").unwrap();
    leptos::mount::mount_to(target.unchecked_into(), App).forget();
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn requires_a_release_and_catalog_match() {
        assert!(command(None, "ningfu-phase1", "server-01").is_none());
        assert!(command(Some(("rev", "tag")), "ningfu-phase1", "other").is_none());
        let cmd = command(Some(("rev", "tag")), "ningfu-phase1", "server-01").unwrap();
        assert!(cmd.contains("'github:sctmes/kun-deployment/rev?dir=assembly'"));
        assert!(cmd.contains("/releases/download/tag/"));
        assert!(cmd.contains("\"$PWD/ningfu-phase1-server-01.tar.zst\""));
    }
}
