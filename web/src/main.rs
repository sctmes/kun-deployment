use wasm_bindgen::JsCast;
use leptos::prelude::*;

use serde::Deserialize;
use std::{collections::BTreeMap, net::Ipv4Addr, sync::LazyLock};

const REPO: &str = "sctmes/kun-deployment";
const INSTALLER_RELEASE: &str = include_str!("../.release/tag.txt");

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Site {
    site: String,
    display_name: String,
    delivery_revision: u32,
    vip: String,
    nodes: BTreeMap<String, Node>,
}

#[derive(Deserialize)]
struct Node {
    role: String,
    interfaces: Interfaces,
}

#[derive(Deserialize)]
struct Interfaces {
    business: Interface,
    management: Option<Interface>,
}

#[derive(Deserialize)]
struct Interface {
    name: String,
    address: String,
}

static SITES: LazyLock<[Site; 1]> = LazyLock::new(|| {
    [serde_json::from_str(include_str!("../.release/ningfu-inventory.json"))
        .expect("invalid public site inventory")]
});

fn location(id: &str) -> Option<&'static Site> {
    SITES.iter().find(|s| s.site == id)
}

impl Site {
    fn archive(&self) -> String {
        format!("kun-{}-r{}.tar.zst", self.site, self.delivery_revision)
    }

    fn ready_url(&self) -> String {
        let (ip, _) = self.vip.split_once('/').expect("VIP without a prefix");
        format!("http://{ip}:10584/health/ready")
    }
}

impl Interface {
    fn subnet(&self) -> (Ipv4Addr, u32) {
        let (_, prefix) = self.address.split_once('/').expect("address without a prefix");
        let width: u32 = prefix.parse().expect("invalid IPv4 prefix");
        assert!(width <= 32);
        (Ipv4Addr::from(u32::MAX.checked_shl(32 - width).unwrap_or(0)), width)
    }

    fn network(&self) -> String {
        let (address, _) = self.address.split_once('/').expect("address without a prefix");
        let (mask, width) = self.subnet();
        let ip: Ipv4Addr = address.parse().expect("invalid IPv4 address");
        format!("{}/{}", Ipv4Addr::from(u32::from(ip) & u32::from(mask)), width)
    }
}

fn installer_ref() -> String {
    let tag = INSTALLER_RELEASE.trim();
    assert!(!tag.is_empty() && tag.bytes().all(|b| b.is_ascii_alphanumeric() || b"-._".contains(&b)));
    format!("https://github.com/{REPO}/releases/tag/{tag}")
}

fn command(site: &Site) -> String {
    let tag = INSTALLER_RELEASE.trim();
    let id = &site.site;
    let archive = site.archive();
    format!(
        r#"nix --extra-experimental-features 'nix-command flakes' run --no-write-lock-file \
  'github:{REPO}/{tag}?dir=assembly' -- \
  {id} \
  'https://github.com/{REPO}/releases/download/{tag}/kun-runtime-x86_64-linux.tar.zst' \
  "$PWD/{archive}""#
    )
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

#[component]
fn App() -> impl IntoView {
    let (site, set_site) = signal(String::new());
    let (node, set_node) = signal(String::new());
    let (new_site, set_new_site) = signal(false);
    let empty = || view! { <p>"先选择现场和机器，这里会显示对应命令。"</p> };
    view! {
        <div class="machine-picker">
            <h3>"选择要装的机器"</h3>
            {move || (location(&site.get()).and_then(|s| s.nodes.get(&node.get())).is_some_and(|n| n.role == "witness")).then(|| view! {
                <p class="picker-help"><a class="dashed" href="#witness">"不知道什么是见证节点？"</a></p>
            })}
            <div class="fields">
                <label for="site">"现场"
                    <select id="site" on:change=move |ev| {
                        set_site.set(event_target_value(&ev)); set_node.set(String::new()); set_new_site.set(false);
                    }>
                        <option value="">"请选择"</option>
                        {SITES.iter().map(|s| view! { <option value=s.site.as_str()>{s.display_name.as_str()}</option> }).collect_view()}
                    </select>
                </label>
                <label for="node">"机器"
                    <select id="node" disabled=move || site.get().is_empty()
                        prop:value=move || node.get()
                        on:change=move |ev| set_node.set(event_target_value(&ev))>
                        <option value="">"请选择"</option>
                        {move || location(&site.get()).into_iter()
                            .flat_map(|s| s.nodes.iter())
                            .map(|(id, node)| {
                                let role = if node.role == "witness" { "见证节点" } else { "数据节点" };
                                view! { <option value=id.as_str()>{format!("{id}（{role}）")}</option> }
                            }).collect_view()}
                    </select>
                </label>
            </div>
            <div class="mode-choice">
                <input type="checkbox" id="new-site" aria-labelledby="new-site-label"
                    disabled=move || site.get().is_empty()
                    prop:checked=move || new_site.get()
                    on:change=move |ev| set_new_site.set(event_target_checked(&ev))/>
                <a class="dashed mode-help" href="#first-start-help">
                    <span id="new-site-label">"全新站点首次上线"</span><sup aria-hidden="true">"[?]"</sup>
                </a>
            </div>
        </div>
        <div class="tool-pane" data-for="bundle">
            {move || if let Some(site_config) = location(&site.get()) {
                view! {
                    <Snippet id="create-dir" title="① Ubuntu · 建立制包目录" value={"mkdir -p ~/kun-install && cd ~/kun-install".to_owned()}/>
                    <Snippet id="assemble" title="② Ubuntu · 生成安装包" value=command(site_config)/>
                    <p>"安装包："<code id="site-archive">{site_config.archive()}</code></p>
                    <button type="button" id="save-offline" disabled=move || node.get().is_empty()>"保存所选机器的离线装机单"</button>
                }.into_any()
            } else { empty().into_any() }}
        </div>
        <div class="tool-pane" data-for="install">
            {move || if let Some((site_config, selected)) = location(&site.get())
                .and_then(|s| s.nodes.get(&node.get()).map(|n| (s, n))) {
                let node = node.get();
                let archive = site_config.archive();
                let nic = &selected.interfaces.business.name;
                let prefix = &selected.interfaces.business.address;
                let (mask, width) = selected.interfaces.business.subnet();
                let business_network = selected.interfaces.business.network();
                let management = selected.interfaces.management.as_ref().map(|nic| {
                    format!("管理网（{}）只用于装机后的远程维护。", nic.network())
                }).unwrap_or_default();
                let network = format!("nmcli device status\nsudo nmcli con add type ethernet ifname {nic} con-name kun-install ipv4.method manual ipv4.addresses {prefix}\nsudo nmcli con up kun-install\nip -br addr show {nic}");
                let mode = if new_site.get() { " --new-site" } else { "" };
                let install = format!(r#"cd ~/kun-install &&
tar --zstd --occurrence=1 -xOf {archive} install.sh > install.sh &&
bash install.sh {archive} {node}{mode}"#);
                view! {
                    <p class="callout" id="install-network"><strong>{format!("{}：装机和验收接业务网（{}）。", site_config.display_name, business_network)}</strong>{" "}{management}</p>
                    <p id="laptop-network"><strong>"笔记本网络"</strong><br/>{format!("子网掩码 {mask}（前缀长度 {width}）。填现场分配给笔记本的业务网地址，不填服务器地址或业务入口地址。")}</p>
                    <Snippet id="server-ip" title="① 服务器屏幕 · 设置固定 IP" value=network/>
                    <Snippet id="live-password" title="② 服务器屏幕 · 设置临时密码" value={"passwd".to_owned()}/>
                    <Snippet id="install-node" title="③ Ubuntu · 开始安装" value=install/>
                }.into_any()
            } else { empty().into_any() }}
        </div>
        <div class="tool-pane" data-for="check">
            {move || if let Some(location) = location(&site.get()) {
                let site_name = location.display_name.as_str();
                let url = location.ready_url();
                view! {
                    <h3>"检查 KUN 是否就绪"</h3>
                    <p id="business-network"><strong>{site_name}</strong>" · 沿用装机时的业务网连接。"</p>
                    <p><a id="ready-link" class="dashed" href=url.clone()>"打开 KUN 就绪检查 ↗"</a></p>
                    <Snippet id="ready-url" title="浏览器地址" value=url.to_owned()/>
                }.into_any()
            } else { empty().into_any() }}
        </div>
    }
}

fn main() {
    let document = web_sys::window().unwrap().document().unwrap();
    let release = document.get_element_by_id("installer-release").unwrap();
    release.set_attribute("href", &installer_ref()).unwrap();
    let target = document.get_element_by_id("selector").unwrap();
    leptos::mount::mount_to(target.unchecked_into(), App).forget();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn installer_and_asset_use_the_same_release() {
        let site = location("ningfu-phase1").unwrap();
        let tag = INSTALLER_RELEASE.trim();
        assert!(installer_ref().ends_with(&format!("/tag/{tag}")));
        let cmd = command(site);
        assert!(cmd.contains(&format!("github:{REPO}/{tag}?dir=assembly")));
        assert!(cmd.contains(&format!("/releases/download/{tag}/")));
        assert!(cmd.contains(&format!("\"$PWD/{}\"", site.archive())));
    }

    #[test]
    fn site_supplies_node_commands_and_network_values() {
        let site = location("ningfu-phase1").unwrap();
        assert_eq!(site.nodes.len(), 3);
        let witness = &site.nodes["manager"];
        assert_eq!(witness.role, "witness");
        let network = witness.interfaces.business.network();
        assert!(site.nodes.values().all(|n| n.interfaces.business.network() == network));
        assert!(site.nodes.values().filter_map(|n| n.interfaces.management.as_ref())
            .all(|m| m.network() != network));
        assert!(site.ready_url().ends_with(":10584/health/ready"));
    }

    #[test]
    fn network_and_readiness_use_the_inventory_addresses() {
        let interface = Interface { name: "eth0".into(), address: "192.0.2.67/26".into() };
        assert_eq!(interface.network(), "192.0.2.64/26");
        let site = Site {
            site: "fixture".into(), display_name: "fixture".into(), delivery_revision: 1,
            vip: "192.0.2.68/32".into(), nodes: BTreeMap::new(),
        };
        assert_eq!(site.ready_url(), "http://192.0.2.68:10584/health/ready");
    }
}
