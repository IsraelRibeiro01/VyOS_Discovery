# VyOS Discovery Tool

## 📋 Índice
- [Visão Geral](#visão-geral)
- [Funcionalidades](#funcionalidades)
- [Configuração](#configuração)
- [Fluxo de Execução](#fluxo-de-execução)
- [Diagramas](#diagramas)
- [Estrutura do Código](#estrutura-do-código)
- [Uso](#uso)

## 🚀 Visão Geral

O **VyOS Discovery Tool** é um script Python que automatiza a descoberta e registro de dispositivos VyOS no NetBox. Ele coleta informações de configuração, interfaces e endereços IP diretamente dos dispositivos VyOS e os sincroniza com sua instância NetBox.

## ✨ Funcionalidades

- **🔍 Descoberta Automática** - Conecta-se ao VyOS via NAPALM
- **📊 Coleta de Dados** - Obtém facts, interfaces e endereços IP
- **🔄 Sincronização NetBox** - Cria/atualiza automaticamente:
  - Fabricantes (Manufacturers)
  - Tipos de Dispositivo (Device Types)
  - Sites
  - Funções (Roles)
  - Dispositivos
  - Interfaces
  - Endereços IP
- **🛡️ Fallback Robusto** - Múltiplas estratégias para coleta de dados
- **🔐 Segurança** - Configuração externa para credenciais

## ⚙️ Configuração

### Criando o Arquivo de Configuração

Crie um arquivo chamado `.vyos_discovery_config` no mesmo diretório do script:

```bash
# .vyos_discovery_config
VYOS_IP=192.168.1.7
VYOS_USER=vyos
VYOS_PASS=sua_senha_aqui
NETBOX_URL=http://192.168.1.9:8000
NETBOX_TOKEN=sua_token_netbox_aqui
```

### Protegendo suas Credenciais

```bash
# Adicione ao .gitignore
echo ".vyos_discovery_config" >> .gitignore

# Defina permissões seguras
chmod 600 .vyos_discovery_config
```

### Variáveis de Configuração

| Variável | Descrição | Exemplo |
|----------|-----------|---------|
| `VYOS_IP` | IP do dispositivo VyOS | `192.168.1.7` |
| `VYOS_USER` | Usuário SSH | `vyos` |
| `VYOS_PASS` | Senha SSH | `123456` |
| `NETBOX_URL` | URL da instância NetBox | `http://192.168.1.9:8000` |
| `NETBOX_TOKEN` | Token API NetBox | `abc123...` |

## 🔄 Fluxo de Execução

### Diagrama de Sequência

```mermaid
sequenceDiagram
    participant U as Usuário
    participant S as Script
    participant V as VyOS
    participant N as NetBox

    U->>S: Executa script
    S->>S: Carrega configurações
    S->>V: Conexão NAPALM
    V->>S: Retorna facts
    S->>V: Coleta interfaces
    alt Sucesso NAPALM
        V->>S: Dados estruturados
    else Falha NAPALM
        S->>V: Comandos CLI fallback
        V->>S: Output texto
        S->>S: Parsing manual
    end
    
    S->>N: Cria/valida fabricante
    S->>N: Cria/valida site
    S->>N: Cria/valida device type
    S->>N: Cria/valida role
    S->>N: Cria/valida dispositivo
    loop Para cada interface
        S->>N: Cria/valida interface
        loop Para cada IP
            S->>N: Cria/associa IP
        end
    end
    S->>U: Relatório final
```

### Diagrama de Arquitetura

```mermaid
graph TB
    subgraph "Configuração"
        CFG[.vyos_discovery_config]
    end
    
    subgraph "VyOS Discovery Tool"
        MAIN[Script Principal]
        NAP[Driver NAPALM]
        NB[API NetBox]
        PARSER[Parsers CLI]
    end
    
    subgraph "Fontes de Dados"
        VYOS[Dispositivo VyOS]
        subgraph "Métodos Coleta"
            NAPALM[NAPALM Native]
            CLI[Comandos CLI]
            FACTS[Interface Facts]
        end
    end
    
    subgraph "NetBox"
        NB_OBJ[Objetos NetBox]
        subgraph "Entidades"
            DEV[Devices]
            INT[Interfaces]
            IP[IP Addresses]
            SITE[Sites]
            MFG[Manufacturers]
        end
    end
    
    CFG --> MAIN
    MAIN --> NAP
    MAIN --> NB
    MAIN --> PARSER
    
    NAP --> VYOS
    PARSER --> CLI
    CLI --> VYOS
    
    NAP --> NAPALM
    NAP --> FACTS
    
    NB --> NB_OBJ
    NB_OBJ --> DEV
    NB_OBJ --> INT
    NB_OBJ --> IP
    NB_OBJ --> SITE
    NB_OBJ --> MFG
```

## 🏗️ Estrutura do Código

### Funções Principais

```mermaid
graph LR
    subgraph "Configuração"
        A[load_config]
        B[slugify]
    end
    
    subgraph "Parsing VyOS"
        C[parse_vyos_show_interfaces]
        D[parse_vyos_ip_addresses]
        E[get_interface_type]
    end
    
    subgraph "NetBox - Ensure Objects"
        F[ensure_manufacturer]
        G[ensure_device_type]
        H[ensure_role]
        I[ensure_site]
    end
    
    subgraph "NetBox - Device Management"
        J[create_or_get_device]
        K[find_interface_obj]
        L[create_interface]
        M[create_ip_for_interface]
    end
    
    subgraph "Fallback Methods"
        N[get_interface_ips_via_cli]
    end
    
    A --> C
    B --> F
    B --> G
    B --> H
    B --> I
    C --> J
    D --> M
    E --> L
    F --> G
    G --> J
    H --> J
    I --> J
    J --> K
    K --> L
    L --> M
    N --> D
```

### Detalhamento das Funções

#### 🎯 Funções de Configuração
- **`load_config()`**: Carrega credenciais do arquivo externo
- **`slugify()`**: Normaliza strings para slugs (URL-friendly)

#### 🔍 Parsers VyOS
- **`parse_vyos_show_interfaces()`**: Interpreta output de `show interfaces`
- **`parse_vyos_ip_addresses()`**: Extrai IPs de blocos de configuração
- **`get_interface_type()`**: Mapeia nomes de interfaces para tipos NetBox

#### 🏢 Gerenciamento NetBox
- **Funções `ensure_*()`**: Garantem existência de objetos (idempotentes)
- **`create_or_get_device()`**: Cria ou recupera dispositivo existente
- **`create_interface()`**: Cria interfaces com tipo apropriado
- **`create_ip_for_interface()`**: Associa IPs às interfaces

#### 🛡️ Estratégias de Fallback
```python
# Hierarquia de métodos de coleta
1. NAPALM get_interfaces() → Dados estruturados
2. NAPALM get_interfaces_ip() → IPs estruturados
3. CLI 'show interfaces' → Parsing manual
4. CLI 'show interfaces address' → Parsing alternativo
5. Facts da interface_list → Fallback final
6. IP manual para eth0 → Último recurso
```

## 🚀 Uso

### Execução Básica
```bash
python vyos_discovery.py
```

### Saída Esperada
```
[+] Conectando ao VyOS via NAPALM...
[+] Conectado ao vyos-router
[+] Coletando dados...
Facts: {'hostname': 'vyos-router', 'model': 'VyOS', ...}
Interfaces encontradas: ['eth0', 'eth1', 'lo']
IPs encontrados: {'eth0': ['192.168.1.7/24']}
[+] Device in NetBox: vyos-router (id=42)
[+] Created interface eth0 (id=101, type=1000base-t)
[+] Created/associated IP 192.168.1.7/24 for interface eth0
[✓] Coleta concluída e registrada no NetBox.
```

### Fluxo de Tratamento de Erros

```mermaid
graph TD
    A[Início] --> B[Conectar VyOS]
    B --> C{Sucesso?}
    C -->|Não| D[Erro: Falha conexão]
    C -->|Sim| E[Coletar Facts]
    E --> F[Coletar Interfaces]
    F --> G{NAPALM funciona?}
    G -->|Sim| H[Usar dados NAPALM]
    G -->|Não| I[Tentar CLI fallback]
    I --> J{CLI funciona?}
    J -->|Não| K[Usar interface_list]
    J -->|Sim| L[Parsing manual]
    H --> M[Coletar IPs]
    L --> M
    K --> M
    M --> N{IPs encontrados?}
    N -->|Não| O[Tentar métodos alternativos]
    N -->|Sim| P[Registrar NetBox]
    O --> Q{IPs encontrados?}
    Q -->|Não| R[IP manual eth0]
    Q -->|Sim| P
    R --> P
    P --> S[Fim]
    D --> T[Encerrar]
```

## 🛠️ Dependências

```bash
pip install napalm pynetbox
```

## 📝 Notas Importantes

1. **Segurança**: O arquivo de configuração nunca deve ser commitado
2. **Idempotência**: O script pode ser executado múltiplas vezes sem duplicar dados
3. **Resiliência**: Múltiplas estratégias de fallback garantem coleta de dados
4. **Compatibilidade**: Testado com VyOS 1.3+ e NetBox 3.0+

## 🐛 Solução de Problemas

### Problemas Comuns
- **Timeout NAPALM**: Verifique conectividade e credenciais
- **Erro NetBox**: Valide token API e URL
- **Interfaces sem IP**: O script usa fallback automático

### Logs de Depuração
O script fornece logs detalhados para diagnóstico:
```bash
[i] Tentando método alternativo para obter IPs...
[DEBUG] Criando interface eth0 com tipo 1000base-t
[i] IP 192.168.1.7/24 já estava associado à interface eth0
```

Este tool é essencial para administradores de rede que desejam automatizar o inventory de dispositivos VyOS no NetBox! 🎯
