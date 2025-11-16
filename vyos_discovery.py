#!/usr/bin/env python3
"""
vyos_discovery_fixed.py
Conecta ao VyOS via NAPALM, coleta facts, interfaces e IPs (com fallback),
e registra automaticamente no NetBox via API (cria manufacturer/device_type/site/role/device/interfaces/IPs).
"""

import re
import os
import sys
import unicodedata
from napalm import get_network_driver
import pynetbox

# ----------------- CONFIGURAÇÕES -----------------
def load_config(config_file='.vyos_discovery_config'):
    """Carrega configurações de arquivo externo"""
    config = {}
    try:
        with open(config_file, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#'):
                    key, value = line.split('=', 1)
                    config[key.strip()] = value.strip()
        return config
    except Exception as e:
        print(f"[!] Erro ao carregar arquivo de configuração: {e}")
        sys.exit(1)

# Carrega configurações
config = load_config()

VYOS_IP = config.get('VYOS_IP')
VYOS_USER = config.get('VYOS_USER')
VYOS_PASS = config.get('VYOS_PASS')
NETBOX_URL = config.get('NETBOX_URL')
NETBOX_TOKEN = config.get('NETBOX_TOKEN')

# Valida configurações obrigatórias
if not all([VYOS_IP, VYOS_USER, VYOS_PASS, NETBOX_URL, NETBOX_TOKEN]):
    print("[!] Configurações incompletas no arquivo .vyos_discovery_config")
    sys.exit(1)
# -------------------------------------------------

# Inicializa API NetBox
nb = pynetbox.api(NETBOX_URL, token=NETBOX_TOKEN)

def slugify(value: str) -> str:
    """Simple slugify: ascii, lower, replace spaces with dashes, keep alnum and -."""
    if not value:
        return ""
    value = str(value)
    value = unicodedata.normalize('NFKD', value).encode('ascii', 'ignore').decode('ascii')
    value = re.sub(r'[^\w\s-]', '', value).strip().lower()
    return re.sub(r'[-\s]+', '-', value)

def parse_vyos_show_interfaces(output_text):
    """
    Parser simples para 'show interfaces' do VyOS.
    Retorna dict { iface_name: { 'is_up': bool, 'mac_address': str or None, 'addresses': [ip] } }
    """
    interfaces_parsed = {}
    if not output_text:
        return interfaces_parsed

    # Regex para blocos 'ethernet eth0 { ... }' ou 'loopback lo { ... }'
    block_re = re.compile(r'^\s*(ethernet|loopback)\s+([^\s{]+)\s*\{(.*?)^\s*\}', re.DOTALL | re.MULTILINE)
    for m in block_re.finditer(output_text):
        name = m.group(2).strip()
        body = m.group(3)
        # hw-id -> MAC
        hw_match = re.search(r'hw-id\s+([0-9a-fA-F:]{8,})', body)
        mac = hw_match.group(1).strip() if hw_match else None
        # addresses (ex.: address 192.168.1.7/24  or address dhcp)
        addresses = [am.group(1).strip() for am in re.finditer(r'address\s+([0-9a-fA-F\.:/]+)', body)]
        # is_up heuristic: se existir 'disable' então False, senão True
        is_up = not bool(re.search(r'\bdisable\b', body))
        interfaces_parsed[name] = {
            'is_up': is_up,
            'mac_address': mac,
            'addresses': addresses
        }
    return interfaces_parsed

def parse_vyos_ip_addresses(output_text):
    """
    Parser para 'show interfaces' focado em extrair endereços IP
    Retorna dict { iface_name: [ip_addresses] }
    """
    ips_by_interface = {}
    if not output_text:
        return ips_by_interface

    # Procura por blocos de interface e seus endereços IP
    interface_blocks = re.findall(r'(\w+)\s+(\w+)\s*\{([^}]+)\}', output_text)
    
    for iface_type, iface_name, block_content in interface_blocks:
        # Encontra endereços IP no bloco
        ip_matches = re.findall(r'address\s+([0-9a-fA-F\.:]+/[0-9]{1,3})', block_content)
        if ip_matches:
            ips_by_interface[iface_name] = ip_matches
    
    return ips_by_interface

def get_interface_type(iface_name):
    """Determina o tipo de interface baseado no nome"""
    if iface_name.startswith('lo'):
        return 'virtual'
    elif iface_name.startswith('eth') or iface_name.startswith('enet') or iface_name.startswith('ge'):
        return '1000base-t'
    elif iface_name.startswith('vti'):
        return 'virtual'
    elif iface_name.startswith('tun') or iface_name.startswith('gre'):
        return 'tunnel'
    elif iface_name.startswith('vlan'):
        return 'virtual'
    elif iface_name.startswith('bond'):
        return 'lag'
    elif iface_name.startswith('br'):
        return 'bridge'
    else:
        return 'other'

def ensure_manufacturer(name):
    m = nb.dcim.manufacturers.get(name=name)
    if m:
        return m
    payload = {"name": name, "slug": slugify(name)}
    return nb.dcim.manufacturers.create(payload)

def ensure_device_type(manufacturer_obj, model_name):
    """Garante que o device type existe, com fallback seguro"""
    if not model_name:
        model_name = "VyOS-Generic"
    
    # Tenta encontrar por model
    try:
        dtype = nb.dcim.device_types.get(model=model_name, manufacturer_id=manufacturer_obj.id)
        if dtype:
            return dtype
    except Exception:
        pass
    
    # Tenta encontrar por slug
    slug = slugify(model_name)
    try:
        dtype = nb.dcim.device_types.get(slug=slug, manufacturer_id=manufacturer_obj.id)
        if dtype:
            return dtype
    except Exception:
        pass
    
    # Se não encontrou, cria
    payload = {
        "manufacturer": manufacturer_obj.id,
        "model": model_name,
        "slug": slug,
    }
    try:
        return nb.dcim.device_types.create(payload)
    except Exception as e:
        print(f"[!] ensure_device_type error: {e}")
        # Fallback para um device type genérico
        try:
            return nb.dcim.device_types.get(model="VyOS-Generic", manufacturer_id=manufacturer_obj.id)
        except Exception:
            # Último fallback - pega qualquer device type do VyOS
            fallback = nb.dcim.device_types.filter(manufacturer_id=manufacturer_obj.id)
            if fallback:
                return list(fallback)[0]  # Convert RecordSet to list and take first
            raise

def ensure_role(name):
    r = nb.dcim.device_roles.get(name=name)
    if r:
        return r
    return nb.dcim.device_roles.create({"name": name, "slug": slugify(name)})

def ensure_site(name, slug=None):
    s = nb.dcim.sites.get(name=name)
    if s:
        return s
    if not slug:
        slug = slugify(name)
    return nb.dcim.sites.create({"name": name, "slug": slug})

def create_or_get_device(name, dtype, role, site, serial=None):
    """Cria ou recupera device, compatível com NetBox v3+"""
    d = nb.dcim.devices.get(name=name)
    if d:
        return d
    
    # Tenta com role (NetBox v3+)
    payload = {
        "name": name,
        "device_type": dtype.id,
        "role": role.id,
        "site": site.id,
        "serial": serial or ""
    }
    
    try:
        return nb.dcim.devices.create(payload)
    except Exception as e:
        print(f"[!] create_or_get_device error: {e}")
        # Tenta encontrar o device novamente antes de falhar
        d = nb.dcim.devices.get(name=name)
        if d:
            return d
        raise

def find_interface_obj(device_id, iface_name):
    """Encontra interface - CORRIGIDO para lidar com RecordSet"""
    try:
        results = nb.dcim.interfaces.filter(device_id=device_id, name=iface_name)
        if results:
            # Converte RecordSet para lista e pega o primeiro elemento
            return list(results)[0]
        return None
    except Exception as e:
        print(f"[!] Erro ao buscar interface {iface_name}: {e}")
        return None

def create_interface(device_id, iface_name, enabled=None, mac=None):
    """Cria interface com tipo apropriado"""
    iface_type = get_interface_type(iface_name)
    payload = {
        "device": device_id, 
        "name": iface_name,
        "type": iface_type
    }
    if enabled is not None:
        payload["enabled"] = bool(enabled)
    if mac:
        payload["mac_address"] = mac
    return nb.dcim.interfaces.create(payload)

def create_ip_for_interface(iface_obj, addr_str):
    # addr_str must contain prefix; if not, add /32
    if '/' not in addr_str:
        addr_str = f"{addr_str}/32"
    
    # Verifica se o IP já existe
    try:
        existing_ip = nb.ipam.ip_addresses.get(address=addr_str)
        if existing_ip:
            # Se existe, associa à interface
            existing_ip.assigned_object_type = "dcim.interface"
            existing_ip.assigned_object_id = iface_obj.id
            try:
                existing_ip.save()
                return existing_ip
            except Exception as e:
                print(f"[i] IP {addr_str} já existe mas não pôde ser associado: {e}")
                return None
    except Exception as e:
        print(f"[i] Erro ao verificar IP existente {addr_str}: {e}")
    
    # Cria novo IP
    try:
        return nb.ipam.ip_addresses.create({
            "address": addr_str,
            "assigned_object_type": "dcim.interface",
            "assigned_object_id": iface_obj.id
        })
    except Exception as e:
        print(f"[!] Erro ao criar IP {addr_str}: {e}")
        return None

def get_interface_ips_via_cli(device):
    """Obtém IPs das interfaces via CLI como fallback"""
    try:
        # Tenta obter informações de IP via comandos CLI
        commands = ['show interfaces', 'show ip route', 'show configuration commands | match address']
        cli_output = device.cli(commands)
        
        interfaces_ip = {}
        
        # Parse do comando show interfaces
        if 'show interfaces' in cli_output:
            interfaces_ip.update(parse_vyos_ip_addresses(cli_output['show interfaces']))
        
        # Se ainda não encontrou IPs, tenta métodos alternativos
        if not interfaces_ip:
            print("[i] Tentando método alternativo para obter IPs...")
            try:
                # Tenta executar comando específico para obter IPs
                ip_output = device.cli(['show interfaces address'])
                if ip_output and 'show interfaces address' in ip_output:
                    interfaces_ip.update(parse_vyos_ip_addresses(ip_output['show interfaces address']))
            except Exception:
                pass
        
        return interfaces_ip
    except Exception as e:
        print(f"[!] Falha ao obter IPs via CLI: {e}")
        return {}

# ----------------- Execução -----------------
print("[+] Conectando ao VyOS via NAPALM...")
driver = get_network_driver("vyos")
device = driver(hostname=VYOS_IP, username=VYOS_USER, password=VYOS_PASS)

# open
try:
    device.open()
except Exception as e:
    print(f"[!] Falha ao abrir conexão NAPALM com {VYOS_IP}: {e}")
    sys.exit(1)

# get facts
try:
    facts = device.get_facts() or {}
    print(f"[+] Conectado ao {facts.get('hostname', VYOS_IP)}")
except Exception as e:
    print(f"[!] Não foi possível obter facts: {e}")
    facts = {}

# Try get_interfaces(); if fail/empty, try CLI 'show interfaces'; if still fail, use facts['interface_list']
interfaces = {}
interfaces_ip = {}

try:
    intf_result = device.get_interfaces()
    if intf_result:
        interfaces = intf_result
        print(f"[i] get_interfaces() returned {len(interfaces)} entries")
        
        # Tenta obter IPs via NAPALM
        try:
            interfaces_ip_data = device.get_interfaces_ip()
            if interfaces_ip_data:
                # Processa os dados de IP do NAPALM
                for iface_name, ip_data in interfaces_ip_data.items():
                    ips = []
                    # IPv4
                    ipv4_data = ip_data.get('ipv4', {})
                    for ip, details in ipv4_data.items():
                        prefix_len = details.get('prefix_length', 32)
                        ips.append(f"{ip}/{prefix_len}")
                    # IPv6
                    ipv6_data = ip_data.get('ipv6', {})
                    for ip, details in ipv6_data.items():
                        prefix_len = details.get('prefix_length', 128)
                        ips.append(f"{ip}/{prefix_len}")
                    if ips:
                        interfaces_ip[iface_name] = ips
                
                print(f"[i] get_interfaces_ip() returned IPs for {len(interfaces_ip)} interfaces")
            else:
                print("[i] get_interfaces_ip() returned empty")
        except Exception as ip_e:
            print(f"[i] get_interfaces_ip() failed: {ip_e}")
            
    else:
        print("[i] get_interfaces() returned empty -> trying CLI fallback")
        raise ValueError("empty get_interfaces")
        
except Exception as e:
    print(f"[i] get_interfaces() failed or empty: {e}")
    # CLI fallback
    try:
        cli_out = device.cli(['show interfaces'])
        cli_text = cli_out.get('show interfaces') if isinstance(cli_out, dict) else str(cli_out)
        if cli_text and cli_text.strip():
            interfaces = parse_vyos_show_interfaces(cli_text)
            print(f"[i] Parsed interfaces from CLI: {list(interfaces.keys())}")
            
            # Para CLI, os IPs já vêm no parser dentro de 'addresses'
            for iface_name, details in interfaces.items():
                if details.get('addresses'):
                    interfaces_ip[iface_name] = details['addresses']
                    
        else:
            # final fallback to facts' interface list
            interface_list = facts.get('interface_list') or facts.get('interfaces') or []
            for name in interface_list:
                interfaces[name] = {"is_up": True, "mac_address": None, "addresses": []}
            print(f"[i] Built interfaces from facts.interface_list: {list(interfaces.keys())}")
    except Exception as cli_e:
        print(f"[i] CLI fallback failed: {cli_e}")
        interface_list = facts.get('interface_list') or facts.get('interfaces') or []
        for name in interface_list:
            interfaces[name] = {"is_up": True, "mac_address": None, "addresses": []}
        print(f"[i] Built interfaces from facts.interface_list: {list(interfaces.keys())}")

# Se ainda não temos IPs, tenta método CLI específico
if not interfaces_ip:
    print("[i] Nenhum IP encontrado via métodos padrão, tentando CLI específico...")
    interfaces_ip = get_interface_ips_via_cli(device)

# Adiciona IP manualmente para eth0 se ainda estiver vazio (fallback)
if not interfaces_ip and 'eth0' in interfaces:
    print("[i] Adicionando IP manualmente para eth0 como fallback...")
    interfaces_ip['eth0'] = [f"{VYOS_IP}/24"]

# ----------------- Criar / garantir objetos no NetBox -----------------
print("[+] Coletando dados...")
print(f"Facts: {facts}")
print(f"Interfaces encontradas: {list(interfaces.keys())}")
print(f"IPs encontrados: {interfaces_ip}")

# Site / Manufacturer / Device Type / Role
try:
    site = ensure_site("Laboratório", slug="laboratorio")
    manufacturer = ensure_manufacturer("VyOS")
    role = ensure_role("Roteador")
    dtype = ensure_device_type(manufacturer, facts.get("model") or "VyOS-Generic")
    
    print(f"[DEBUG] site.id={site.id}, manufacturer.id={manufacturer.id}, role.id={role.id}, device_type.id={dtype.id}")
    
    # Device
    device_name = facts.get("hostname") or f"vyos-{VYOS_IP.replace('.', '-')}"
    dev = create_or_get_device(device_name, dtype, role, site, serial=facts.get("serial_number"))
    print(f"[+] Device in NetBox: {dev.name} (id={dev.id})")
    
except Exception as e:
    print(f"[ERROR] Could not create or retrieve device in NetBox. Aborting: {e}")
    try:
        device.close()
    except Exception:
        pass
    sys.exit(1)

# ----------------- Criar/atualizar interfaces e IPs -----------------
for iface_name, details in interfaces.items():
    try:
        # normaliza details
        if not isinstance(details, dict):
            print(f"[i] Skipping unexpected interface entry for {iface_name} (not a dict)")
            continue

        enabled = details.get('is_up', details.get('is_enabled', True))
        mac = details.get('mac_address') or details.get('hw_id') or None
        
        # Obtém endereços IP para esta interface
        interface_ips = interfaces_ip.get(iface_name, [])
        
        # Se não encontrou IPs via get_interfaces_ip(), tenta obter de outras fontes
        if not interface_ips:
            interface_ips = details.get('addresses') or details.get('ipv4') or details.get('ip_addresses') or []

        print(f"[i] Processando interface {iface_name} - IPs: {interface_ips}")

        # check existing interface - CORRIGIDO
        iface_obj = find_interface_obj(dev.id, iface_name)
        if iface_obj:
            print(f"[i] Interface already exists: {iface_name} (id={iface_obj.id})")
        else:
            try:
                iface_type = get_interface_type(iface_name)
                print(f"[DEBUG] Criando interface {iface_name} com tipo {iface_type}")
                iface_obj = create_interface(dev.id, iface_name, enabled=enabled, mac=mac)
                print(f"[+] Created interface {iface_name} (id={iface_obj.id}, type={iface_type})")
            except Exception as e:
                print(f"[!] Failed to create interface {iface_name}: {e}")
                continue

        # associate addresses (best-effort)
        ip_count = 0
        for addr in interface_ips:
            if addr.lower() in ['dhcp', 'none']:
                continue
            try:
                result = create_ip_for_interface(iface_obj, addr)
                if result:
                    print(f"[+] Created/associated IP {addr} for interface {iface_name}")
                    ip_count += 1
                else:
                    print(f"[i] IP {addr} já estava associado à interface {iface_name}")
            except Exception as e:
                # probably already exists or invalid - skip with note
                print(f"[i] Could not create/associate IP {addr}: {e}")
        
        if ip_count == 0 and interface_ips:
            print(f"[!] Nenhum IP pôde ser associado à interface {iface_name}")

    except Exception as e_iface:
        print(f"[!] Error processing interface {iface_name}: {e_iface}")

# Adicionar o IP de gerenciamento do dispositivo
try:
    management_iface = None
    for iface_name, ips in interfaces_ip.items():
        if any(VYOS_IP in ip for ip in ips):
            management_iface = iface_name
            break
    
    if management_iface:
        iface_obj = find_interface_obj(dev.id, management_iface)
        if iface_obj:
            create_ip_for_interface(iface_obj, f"{VYOS_IP}/32")
            print(f"[+] Added management IP {VYOS_IP} to interface {management_iface}")
except Exception as e:
    print(f"[i] Could not add management IP: {e}")

# fechar conexão napalm
try:
    device.close()
except Exception:
    pass

print("[✓] Coleta concluída e registrada no NetBox.")
