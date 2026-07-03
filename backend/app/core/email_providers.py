"""
Gmail Email Provider for Development
Simplified email system with only Gmail SMTP for dev purposes
"""

import smtplib
import logging
import os
from typing import Optional
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from dataclasses import dataclass
from crewai_tools import BaseTool
from dotenv import load_dotenv

load_dotenv()

@dataclass
class GmailProvider:
    """Gmail SMTP provider configuration"""
    email: str
    password: str  # App password
    display_name: str = ""
    
    def __post_init__(self):
        if not self.display_name:
            self.display_name = self.email.split('@')[0]

class EmailSenderTool(BaseTool):
    """Simple Gmail email sender for development"""
    name: str = "Email Sender"
    description: str = "Send emails via Gmail SMTP for development purposes"
    gmail_provider: Optional[GmailProvider] = None
    
    class Config:
        arbitrary_types_allowed = True
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        object.__setattr__(self, 'gmail_provider', None)  # Use object.__setattr__ to bypass Pydantic
        self.setup_gmail()
    
    def setup_gmail(self):
        """Setup Gmail provider from environment variables"""
        try:
            gmail_email = os.getenv('GMAIL_EMAIL')
            gmail_password = os.getenv('GMAIL_APP_PASSWORD')  # App password, not regular password
            
            if gmail_email and gmail_password:
                provider = GmailProvider(
                    email=gmail_email,
                    password=gmail_password
                )
                object.__setattr__(self, 'gmail_provider', provider)
                logging.info("✅ Gmail provider configured")
            else:
                logging.warning("⚠️ Gmail credentials not found in environment variables")
                logging.info("Add GMAIL_EMAIL and GMAIL_APP_PASSWORD to your .env file")
        except Exception as e:
            logging.error(f"❌ Failed to setup Gmail: {e}")
    
    def send_email(self, to_email: str, subject: str, body: str, from_name: str = None) -> bool:
        """Send email via Gmail SMTP"""
        if not self.gmail_provider:
            logging.error("❌ Gmail provider not configured")
            return False
        
        try:
            # Create message
            msg = MIMEMultipart()
            msg['From'] = f"{from_name or self.gmail_provider.display_name} <{self.gmail_provider.email}>"
            msg['To'] = to_email
            msg['Subject'] = subject
            
            # Detect if body is HTML or plain text
            msg.attach(MIMEText(body, 'html' if '<' in body else 'plain'))
            
            # Send via Gmail SMTP
            with smtplib.SMTP('smtp.gmail.com', 587) as server:
                server.starttls()
                server.login(self.gmail_provider.email, self.gmail_provider.password)
                server.send_message(msg)
            
            logging.info(f"✅ Email sent to {to_email}")
            return True
            
        except Exception as e:
            logging.error(f"❌ Failed to send email to {to_email}: {e}")
            return False
    
    def _run(self, to_email: str, subject: str, body: str, from_name: str = None) -> str:
        """CrewAI tool interface"""
        success = self.send_email(to_email, subject, body, from_name)
        
        if success:
            return f"✅ Email successfully sent to {to_email}"
        else:
            return f"❌ Failed to send email to {to_email}. Check Gmail configuration and app password."

# Simple interface functions
def setup_gmail_dev(email: str = None, app_password: str = None) -> bool:
    """Setup Gmail for development use"""
    try:
        if not email:
            email = os.getenv('GMAIL_EMAIL')
        if not app_password:
            app_password = os.getenv('GMAIL_APP_PASSWORD')
        
        if not email or not app_password:
            print("❌ Gmail setup failed: Missing email or app password")
            print("\n🔧 To setup Gmail:")
            print("1. Enable 2-factor authentication on your Gmail account")
            print("2. Generate an app password: https://support.google.com/accounts/answer/185833")
            print("3. Add to your .env file:")
            print("   GMAIL_EMAIL=your.email@gmail.com")
            print("   GMAIL_APP_PASSWORD=your_16_char_app_password")
            return False
        
        # Test connection
        provider = GmailProvider(email=email, password=app_password)
        
        with smtplib.SMTP('smtp.gmail.com', 587) as server:
            server.starttls()
            server.login(provider.email, provider.password)
        
        print(f"✅ Gmail configured successfully for {email}")
        return True
        
    except Exception as e:
        print(f"❌ Gmail setup failed: {e}")
        return False

# Backward compatibility - simplified manager
class EmailProviderManager:
    """Simplified email manager for development"""
    
    def __init__(self, user_id: str = "dev"):
        self.user_id = user_id
        self.email_tool = EmailSenderTool()
    
    def get_email_tool(self) -> EmailSenderTool:
        """Get the email sender tool"""
        return self.email_tool
    
    def is_configured(self) -> bool:
        """Check if email is configured"""
        return self.email_tool.gmail_provider is not None