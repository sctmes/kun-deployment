use wasm_bindgen::JsCast;
use leptos::prelude::*;

struct Site {
    id: &'static str,
    name: &'static str,
    ready_url: &'static str,
    business_prefix: &'static str,
    nodes: &'static [(&'static str, &'static str)],
}

const SITES: &[Site] = &[Site {
    id: "ningfu-phase1",
    name: "宁福一期",
    ready_url: "http://192.168.126.236:10584/health/ready",
    business_prefix: "业务网：子网掩码 255.255.255.0（前缀长度 24）。填现场分配给这台笔记本的业务网地址。",
    nodes: &[
        ("server-01", "server-01（数据节点）"),
        ("server-02", "server-02（数据节点）"),
        ("manager", "manager（见证节点）"),
    ],
}];

// Set only when the pinned assembler supports this catalog and its asset is public.
const RELEASE: Option<(&str, &str)> = Some(("f8575fbcbc2766ea970b895db5fd52fa71e2edc6", "runtime-3.0.0-rc.1"));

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
  "$PWD/{site}-{node}-offline-v2.tar.zst""#
    ))
}


#[component]
fn Snippet(id: &'static str, title: &'static str, value: String) -> impl IntoView {
    view! {
        <div class="snippet">
            <div><strong>{title}</strong><button type="button" data-copy=id>"复制"</button></div>
            <pre><code id=id>{value}</code></pre>
        </div>
    }
}

fn install_network(node: &str) -> Option<(&'static str, &'static str, &'static str)> {
    match node {
        "server-01" => Some(("enp59s0f0np0", "192.168.126.238/24", "192.168.126.238")),
        "server-02" => Some(("enp59s0f0np0", "192.168.126.239/24", "192.168.126.239")),
        "manager" => Some(("enp2s0", "192.168.126.237/24", "192.168.126.237")),
        _ => None,
    }
}

#[component]
fn App() -> impl IntoView {
    let (site, set_site) = signal(String::new());
    let (node, set_node) = signal(String::new());
    let (new_site, set_new_site) = signal(false);
    let empty = || view! { <p>"先选择现场和机器，这里会显示对应命令。"</p> };
    view! {
        <div class="machine-picker">
            <h3>"选择要装的机器"</h3>
            {move || (node.get() == "manager").then(|| view! {
                <p class="picker-help"><a class="dashed" href="#witness">"不知道什么是见证节点？"</a></p>
            })}
            <div class="fields">
                <label for="site">"现场"
                    <select id="site" on:change=move |ev| {
                        set_site.set(event_target_value(&ev)); set_node.set(String::new()); set_new_site.set(false);
                    }>
                        <option value="">"请选择"</option>
                        {SITES.iter().map(|s| view! { <option value=s.id>{s.name}</option> }).collect_view()}
                    </select>
                </label>
                <label for="node">"机器"
                    <select id="node" disabled=move || site.get().is_empty()
                        prop:value=move || node.get()
                        on:change=move |ev| set_node.set(event_target_value(&ev))>
                        <option value="">"请选择"</option>
                        {move || SITES.iter().find(|s| s.id == site.get()).into_iter()
                            .flat_map(|s| s.nodes.iter())
                            .map(|&(id, label)| view! { <option value=id>{label}</option> }).collect_view()}
                    </select>
                </label>
            </div>
            <div class="mode-choice">
                <input type="checkbox" id="new-site" aria-labelledby="new-site-label"
                    disabled=move || node.get().is_empty()
                    prop:checked=move || new_site.get()
                    on:change=move |ev| set_new_site.set(event_target_checked(&ev))/>
                <a class="dashed mode-help" href="#first-start-help">
                    <span id="new-site-label">"全新站点首次上线"</span><sup aria-hidden="true">"[?]"</sup>
                </a>
            </div>
        </div>
        <div class="tool-pane" data-for="bundle">
            {move || if let Some(cmd) = command(RELEASE, &site.get(), &node.get()) {
                view! {
                    <Snippet id="create-dir" title="① Ubuntu · 建立制包目录" value={"mkdir -p ~/kun-install && cd ~/kun-install".to_owned()}/>
                    <Snippet id="assemble" title="② Ubuntu · 生成安装包" value=cmd/>
                    <button type="button" id="save-offline">"保存离线装机单"</button>
                }.into_any()
            } else { empty().into_any() }}
        </div>
        <div class="tool-pane" data-for="install">
            {move || if let Some((nic, prefix, ip)) = install_network(&node.get()) {
                let node = node.get();
                let archive = format!("{}-{node}-offline-v2.tar.zst", site.get());
                let network = format!("nmcli device status\nsudo nmcli con add type ethernet ifname {nic} con-name kun-install ipv4.method manual ipv4.addresses {prefix}\nsudo nmcli con up kun-install\nip -br addr show {nic}");
                let mode = if new_site.get() { " --new-site" } else { "" };
                let install = format!(r#"cd ~/kun-install &&
tar --zstd -xOf {archive} install.sh > install.sh &&
bash install.sh {archive} {ip} {node}{mode}"#);
                view! {
                    <p id="laptop-network"><strong>"笔记本网络"</strong><br/>"宁福一期 · 业务网：子网掩码 255.255.255.0（前缀长度 24）。填现场分配给笔记本的业务网地址，不填服务器地址或业务入口地址。"</p>
                    <Snippet id="server-ip" title="① 服务器屏幕 · 设置固定 IP" value=network/>
                    <Snippet id="live-password" title="② 服务器屏幕 · 设置临时密码" value={"passwd".to_owned()}/>
                    <Snippet id="install-node" title="③ Ubuntu · 开始安装" value=install/>
                }.into_any()
            } else { empty().into_any() }}
        </div>
        <div class="tool-pane" data-for="check">
            {move || if let Some(location) = SITES.iter().find(|s| s.id == site.get() && !node.get().is_empty()) {
                let site_name = location.name;
                let url = location.ready_url;
                view! {
                    <h3>"检查 KUN 是否就绪"</h3>
                    <p id="business-network"><strong>{site_name}</strong><br/>{location.business_prefix}</p>
                    <p><a id="ready-link" class="dashed" href=url>"打开 KUN 就绪检查 ↗"</a></p>
                    <Snippet id="ready-url" title="浏览器地址" value=url.to_owned()/>
                }.into_any()
            } else { empty().into_any() }}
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
        assert!(cmd.contains("\"$PWD/ningfu-phase1-server-01-offline-v2.tar.zst\""));
    }
}
