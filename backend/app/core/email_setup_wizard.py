#!/usr/bin/env python3
"""
Email Provider Setup Wizard
Simple script to help users configure their email providers
"""

import json
import os
from backend.app.core.email_providers import EmailProviderManager, EmailProvider, EMAIL_PROVIDER_TEMPLATES
from backend.app.core import config

def main():
    print("📧 EMAIL PROVIDER SETUP WIZARD")
    print("=" * 50)
    print("Configure your email provider for better deliverability!")
    print("Emails will be sent from YOUR domain, not ours.\n")
    
    # Get user ID
    user_id = input("Enter your user ID (or press Enter for 'default'): ").strip() or "default"
    
    print(f"\nSetting up email for user: {user_id}")
    print("\n🎯 RECOMMENDED EMAIL PROVIDERS:")
    print("=" * 40)
    
    # Display options
    providers = list(EMAIL_PROVIDER_TEMPLATES.items())
    for i, (key, template) in enumerate(providers, 1):
        print(f"\n{i}. {template['name']}")
        print(f"   💰 Cost: {template['cost']}")
        print(f"   📊 Limit: {template['daily_limit']}")
        print(f"   🚀 Deliverability: {template['deliverability']}")
    
    print("\n💡 QUICK RECOMMENDATIONS:")
    print("🔹 New to email marketing? → Choose #1 (Gmail SMTP)")
    print("🔹 Have your own domain? → Choose #3 (Custom SMTP)")
    print("🔹 Need high volume? → Choose #5 (SendGrid)")
    print("🔹 Professional sales? → Choose #4 (Lemlist)")
    
    # Get user choice
    while True:
        try:
            choice = int(input(f"\nChoose your email provider (1-{len(providers)}): "))
            if 1 <= choice <= len(providers):
                selected_key, selected_template = providers[choice - 1]
                break
            else:
                print(f"Please enter a number between 1 and {len(providers)}")
        except ValueError:
            print("Please enter a valid number")
    
    print(f"\n✅ You selected: {selected_template['name']}")
    print(f"📖 Setup Guide:")
    print(selected_template['setup_guide'])
    
    # Configure the provider
    manager = EmailProviderManager(user_id)
    
    if selected_template['type'] == 'smtp':
        provider = setup_smtp_provider(selected_key, selected_template)
    else:
        provider = setup_api_provider(selected_key, selected_template)
    
    if provider:
        manager.add_provider(provider)
        manager.set_active_provider(provider.name)
        
        # Save configuration
        user_config = {
            "user_id": user_id,
            "active_provider": provider.name,
            "providers": {
                provider.name: {
                    "type": provider.type,
                    "config": provider.config,
                    "user_domain": provider.user_domain,
                    "display_name": provider.display_name
                }
            },
            "setup_completed": True,
            "created_at": "2025-10-03"
        }
        
        if config.save_user_email_config(user_id, user_config):
            print(f"\n🎉 SUCCESS! Email provider configured for user {user_id}")
            print(f"📧 Provider: {provider.name}")
            print(f"📨 From Domain: {provider.user_domain}")
            print(f"💾 Configuration saved to: email_config_{user_id}.json")
            
            # Test email option
            test_email = input(f"\nWould you like to send a test email? (y/n): ").strip().lower()
            if test_email == 'y':
                send_test_email(manager, provider)
            
        else:
            print("❌ Failed to save configuration")
    else:
        print("❌ Setup cancelled or failed")

def setup_smtp_provider(key: str, template: dict) -> EmailProvider:
    """Setup SMTP provider with user input"""
    
    print(f"\n🔧 CONFIGURING {template['name']} SMTP")
    print("=" * 40)
    
    config_template = template['config_template']
    config = {}
    
    # Get SMTP details
    config['host'] = input(f"SMTP Host ({config_template.get('host', '')}): ").strip() or config_template.get('host', '')
    config['port'] = int(input(f"SMTP Port ({config_template.get('port', 587)}): ").strip() or config_template.get('port', 587))
    config['use_tls'] = True  # Always use TLS for security
    
    # Get credentials
    print(f"\n📧 EMAIL CREDENTIALS:")
    config['username'] = input(f"Your Email Address: ").strip()
    
    if 'gmail' in key:
        print("💡 For Gmail, use an App Password, not your regular password!")
        print("   Go to: Google Account → Security → App passwords")
    
    config['password'] = input(f"Password/App Password: ").strip()
    
    # Get domain info
    user_domain = config['username'].split('@')[1] if '@' in config['username'] else 'unknown.com'
    display_name = input(f"Display Name (e.g., 'Sales Team'): ").strip() or "Sales Team"
    
    return EmailProvider(
        name=template['name'],
        type='smtp',
        config=config,
        user_domain=user_domain,
        display_name=display_name
    )

def setup_api_provider(key: str, template: dict) -> EmailProvider:
    """Setup API provider with user input"""
    
    print(f"\n🔧 CONFIGURING {template['name']} API")
    print("=" * 40)
    
    config = {}
    
    if 'lemlist' in key:
        config['api_key'] = input("Lemlist API Key: ").strip()
        config['api_url'] = "https://api.lemlist.com/api"
        user_domain = input("Your domain (e.g., yourcompany.com): ").strip()
        
    elif 'sendgrid' in key:
        config['api_key'] = input("SendGrid API Key: ").strip() 
        config['api_url'] = "https://api.sendgrid.com/v3/mail/send"
        user_domain = input("Your verified domain: ").strip()
        
    elif 'mailgun' in key:
        config['api_key'] = input("Mailgun API Key: ").strip()
        config['domain'] = input("Your Mailgun domain: ").strip()
        config['api_url'] = f"https://api.mailgun.net/v3/{config['domain']}/messages"
        user_domain = config['domain']
    
    display_name = input(f"Display Name (e.g., 'Sales Team'): ").strip() or "Sales Team"
    
    return EmailProvider(
        name=template['name'],
        type='api',
        config=config,
        user_domain=user_domain,
        display_name=display_name
    )

def send_test_email(manager: EmailProviderManager, provider: EmailProvider):
    """Send a test email to verify configuration"""
    
    print(f"\n🧪 TESTING EMAIL CONFIGURATION")
    print("=" * 30)
    
    test_email = input("Enter test email address: ").strip()
    
    if not test_email:
        print("❌ No email address provided, skipping test")
        return
    
    try:
        from email_providers import EmailSenderTool
        sender = EmailSenderTool(manager)
        
        result = sender._run(
            to_email=test_email,
            subject="🎉 Email Configuration Test - Success!",
            body="""
            <h2>Congratulations!</h2>
            <p>Your email configuration is working correctly!</p>
            <p><strong>Provider:</strong> {provider_name}</p>
            <p><strong>From:</strong> {user_domain}</p>
            <p><strong>Setup Date:</strong> 2025-10-03</p>
            <hr>
            <p>Your lead generation tool is ready to send professional emails from your domain.</p>
            <p><em>This is a test email from your Lead Generation Tool setup.</em></p>
            """.format(provider_name=provider.name, user_domain=provider.user_domain),
            from_name="Lead Gen Setup"
        )
        
        result_data = json.loads(result)
        if result_data.get("status") == "success":
            print("✅ TEST EMAIL SENT SUCCESSFULLY!")
            print(f"📨 Sent to: {test_email}")
            print(f"📧 Via: {provider.name}")
            print(f"🔗 From: {provider.user_domain}")
        else:
            print("❌ TEST EMAIL FAILED!")
            print(f"Error: {result_data.get('error', 'Unknown error')}")
            
    except Exception as e:
        print(f"❌ TEST FAILED: {e}")

def show_existing_config(user_id: str):
    """Show existing email configuration"""
    
    user_config = config.load_user_email_config(user_id)
    
    if user_config.get("setup_completed"):
        print(f"\n📧 EXISTING EMAIL CONFIG for {user_id}:")
        print("=" * 40)
        print(f"Active Provider: {user_config.get('active_provider')}")
        
        for name, provider_config in user_config.get("providers", {}).items():
            print(f"\n📨 {name}")
            print(f"   Type: {provider_config['type']}")
            print(f"   Domain: {provider_config['user_domain']}")
            print(f"   Display: {provider_config['display_name']}")
    else:
        print(f"\n❌ No email configuration found for user {user_id}")

if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1:
        if sys.argv[1] == "--show":
            user_id = sys.argv[2] if len(sys.argv) > 2 else "default"
            show_existing_config(user_id)
        else:
            print("Usage: python email_setup_wizard.py [--show [user_id]]")
    else:
        main()