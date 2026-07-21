import os
import sys
import json
import logging
from datetime import datetime
from telethon.tl.functions.channels import GetFullChannelRequest

from lamensync_core.config import RESUME_FILE
from lamensync_core.ui_helpers import Colors, color_print, timed_input

def save_resume_state(state):
    """Salva o estado atual da clonagem para retomada posterior - SEM MENSAGEM NA TELA"""
    try:
        with open(RESUME_FILE, "w", encoding="utf-8") as file:
            json.dump(state, file, indent=2)
    except Exception as e:
        logging.error(f"Erro ao salvar estado: {e}")

def load_resume_state():
    """Carrega o estado salvo da clonagem"""
    if not os.path.exists(RESUME_FILE):
        return None
    
    try:
        with open(RESUME_FILE, "r", encoding="utf-8") as file:
            state = json.load(file)
        
        # Validar estado mínimo necessário
        required_keys = ['origin_chat', 'destination_chat', 'last_id', 'scanned', 'cloned', 'ignored', 'errors']
        for key in required_keys:
            if key not in state:
                print(f"Estado inválido: chave '{key}' ausente.")
                return None
        
        return state
    except json.JSONDecodeError:
        print("Erro: Arquivo de estado corrompido ou inválido.")
        return None
    except Exception as e:
        logging.error(f"Erro ao carregar estado: {e}")
        return None

def delete_resume_state():
    """Exclui o arquivo de estado"""
    try:
        if os.path.exists(RESUME_FILE):
            os.remove(RESUME_FILE)
            print("Arquivo de estado excluído.")
    except Exception as e:
        logging.error(f"Erro ao excluir arquivo de estado: {e}")

def display_resume_state(state):
    """Exibe informações sobre o estado salvo"""
    color_print("\n=== ESTADO SALVO ENCONTRADO ===", Colors.CYAN)
    print(f"Canal de origem: {state.get('origin_chat', 'Desconhecido')}")
    if state.get('topic_id'):
        print(f"Tópico: {state['topic_id']}")
    print(f"Canal de destino: {state.get('destination_chat', 'Desconhecido')}")
    print(f"Nome do canal: {state.get('channel_name', 'Desconhecido')}")
    print(f"Última mensagem processada: {state.get('last_id', 'Desconhecido')}")
    print(f"Data da última execução: {state.get('last_run', 'Desconhecida')}")
    print(f"Total processado: {state.get('scanned', 'Desconhecido')} mensagens")
    print(f"Clonadas: {state.get('cloned', 'Desconhecido')}")
    print(f"Ignoradas: {state.get('ignored', 'Desconhecido')}")
    print(f"Erros: {state.get('errors', 'Desconhecido')}")
    print("==============================\n")

def get_destination_option(client, origin_chat, topic_id, state=None, auto_resume=False):
    """Obtém a opção de canal de destino (novo, existente ou retomar)"""
    from lamensync_core.content_handler import create_destination_channel
    
    if state:
        if auto_resume:
            try:
                destination_entity = client.get_input_entity(state['destination_chat'])
                print(f"Retomando no canal: {state.get('channel_name', 'Desconhecido')}")
                return state['destination_chat'], state.get('channel_name', 'Canal desconhecido'), state.get('channel_description', 'Descrição não disponível'), True
            except Exception as e:
                print(f"Erro ao acessar canal de destino salvo: {e}")
                logging.error(f"Erro ao acessar canal de destino no auto-resume: {e}")
                raise SystemExit(1)

        color_print("O que você gostaria de fazer com o canal de destino?", Colors.CYAN)
        print("1 - Retomar clonagem no canal de destino salvo")
        print("2 - Usar um canal de destino diferente")
        print("3 - Criar um novo canal de destino")
        sys.stdout.flush()

        choice = timed_input("Escolha uma opção (1-3): ", timeout=120, default="1")
        
        if choice == "1":
            try:
                destination_entity = client.get_input_entity(state['destination_chat'])
                print(f"Retomando no canal: {state.get('channel_name', 'Desconhecido')}")
                return state['destination_chat'], state.get('channel_name', 'Canal desconhecido'), state.get('channel_description', 'Descrição não disponível'), True
            except Exception as e:
                print(f"Erro ao acessar canal de destino salvo: {e}")
                logging.error(f"Erro ao acessar canal de destino salvo: {e}")
                raise SystemExit(1)
        
        elif choice == "2":
            destination_chat = input("Digite o ID do canal de destino: ").strip()
            try:
                destination_chat = int(destination_chat)
                destination_entity = client.get_input_entity(destination_chat)
                full_channel = client(GetFullChannelRequest(destination_chat))
                channel_name = full_channel.chats[0].title
                channel_description = "Canal existente"
                print(f"Usando canal existente: {channel_name}")
                return destination_chat, channel_name, channel_description, False
            except Exception as e:
                print(f"Erro ao acessar canal de destino: {e}")
                print("Por favor, tente novamente.")
                return get_destination_option(client, origin_chat, topic_id, None)
        
        elif choice == "3":
            destination_chat, channel_name, channel_description = create_destination_channel(client, origin_chat, topic_id)
            return destination_chat, channel_name, channel_description, False
    
    else:
        color_print("\n=== CONFIGURAÇÃO DO CANAL DE DESTINO ===", Colors.CYAN)
        print("1 - Criar um novo canal automaticamente")
        print("2 - Usar um canal existente")
        
        choice = input("Escolha uma opção (1-2): ").strip()
        
        if choice == "1":
            destination_chat, channel_name, channel_description = create_destination_channel(client, origin_chat, topic_id)
            return destination_chat, channel_name, channel_description, False
        
        elif choice == "2":
            destination_chat = input("Digite o ID do canal de destino: ").strip()
            try:
                destination_chat = int(destination_chat)
                destination_entity = client.get_input_entity(destination_chat)
                full_channel = client(GetFullChannelRequest(destination_chat))
                channel_name = full_channel.chats[0].title
                channel_description = "Canal existente"
                print(f"Usando canal existente: {channel_name}")
                return destination_chat, channel_name, channel_description, False
            except Exception as e:
                print(f"Erro ao acessar canal de destino: {e}")
                print("Por favor, tente novamente.")
                return get_destination_option(client, origin_chat, topic_id, None)
    
    print("Opção inválida. Tente novamente.")
    return get_destination_option(client, origin_chat, topic_id, state)
