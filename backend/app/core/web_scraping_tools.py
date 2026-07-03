"""
Web Scraping Contact Finder Tool
Advanced web scraping tool that searches company websites for contact information
"""

import re
import json
import logging
import requests
from urllib.parse import urljoin, urlparse
from crewai_tools import BaseTool, ScrapeWebsiteTool
from typing import List, Dict, Optional, Any

class WebScrapingContactFinder(BaseTool):
    """
    Advanced web scraping tool for finding contact information on company websites
    Searches multiple pages: contact, about, team, leadership pages
    """
    name: str = "Web Scraping Contact Finder"
    description: str = "Scrapes company websites to find email addresses and leadership contact information when APIs fail"
    scraper: Optional[Any] = None
    contact_paths: List[str] = []
    email_patterns: List[str] = []
    leadership_titles: List[str] = []
    
    class Config:
        arbitrary_types_allowed = True
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        object.__setattr__(self, 'scraper', ScrapeWebsiteTool())
        
        # Common page paths to search for contacts
        contact_paths = [
            '/contact',
            '/contact-us',
            '/about',
            '/about-us',
            '/team',
            '/leadership',
            '/management',
            '/executives',
            '/staff',
            '/people',
            '/company/team',
            '/company/leadership'
        ]
        object.__setattr__(self, 'contact_paths', contact_paths)
        
        # Email regex patterns
        email_patterns = [
            r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b',
            r'mailto:([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,})'
        ]
        object.__setattr__(self, 'email_patterns', email_patterns)
        
        # Leadership title patterns
        leadership_titles = [
            r'\b(?:Chief|VP|Vice President|Head of|Director of|Manager)\b.*\b(?:Marketing|Technology|Engineering|Operations|Sales|Growth)\b',
            r'\bCEO\b|\bCTO\b|\bCMO\b|\bCFO\b|\bCOO\b',
            r'\bFounder\b|\bPresident\b|\bManaging Director\b'
        ]
        object.__setattr__(self, 'leadership_titles', leadership_titles)

    def _run(self, company_domain: str, target_titles: List[str] = None) -> str:
        """
        Scrape company website for contact information
        
        Args:
            company_domain: Company domain (e.g., 'shopify.com')
            target_titles: List of target job titles to look for
        """
        
        if target_titles is None:
            target_titles = ["CEO", "CTO", "CMO", "VP of Marketing", "Head of Growth"]
        
        logging.info(f"🕷️ Starting web scraping for {company_domain}")
        
        results = {
            "company_domain": company_domain,
            "emails_found": [],
            "contacts_found": [],
            "pages_scraped": [],
            "status": "success"
        }
        
        base_url = f"https://{company_domain}"
        
        # Try different page variations
        pages_to_try = [base_url] + [base_url + path for path in self.contact_paths]
        
        for page_url in pages_to_try:
            try:
                logging.info(f"🔍 Scraping: {page_url}")
                
                # Scrape the page content
                content = self.scraper._run(website_url=page_url)
                
                if content and len(content) > 100:  # Valid content
                    results["pages_scraped"].append(page_url)
                    
                    # Extract emails
                    emails = self._extract_emails(content)
                    for email in emails:
                        if email not in [e["email"] for e in results["emails_found"]]:
                            results["emails_found"].append({
                                "email": email,
                                "source_page": page_url,
                                "confidence": self._calculate_email_confidence(email, content)
                            })
                    
                    # Extract potential contacts with titles
                    contacts = self._extract_contacts(content, target_titles)
                    for contact in contacts:
                        # Avoid duplicates
                        if not any(c["name"].lower() == contact["name"].lower() 
                                 for c in results["contacts_found"]):
                            contact["source_page"] = page_url
                            results["contacts_found"].append(contact)
                
            except Exception as e:
                logging.warning(f"Failed to scrape {page_url}: {e}")
                continue
        
        # Score and rank results
        results = self._rank_results(results)
        
        logging.info(f"✅ Web scraping completed: {len(results['emails_found'])} emails, {len(results['contacts_found'])} contacts")
        
        return json.dumps(results)
    
    def _extract_emails(self, content: str) -> List[str]:
        """Extract email addresses from page content"""
        emails = set()
        
        for pattern in self.email_patterns:
            matches = re.findall(pattern, content, re.IGNORECASE)
            
            for match in matches:
                email = match if '@' in match else match
                # Filter out common non-contact emails
                if not any(exclude in email.lower() for exclude in 
                          ['noreply', 'no-reply', 'donotreply', 'support@', 'info@', 'hello@']):
                    emails.add(email.lower())
        
        return list(emails)
    
    def _extract_contacts(self, content: str, target_titles: List[str]) -> List[Dict]:
        """Extract contact information with names and titles"""
        contacts = []
        
        # Look for name-title patterns in content
        # This is a simplified version - could be enhanced with NLP
        lines = content.split('\n')
        
        for i, line in enumerate(lines):
            line = line.strip()
            
            # Check if line contains leadership titles
            for title in target_titles:
                if title.lower() in line.lower():
                    # Look for name in surrounding lines
                    name = self._extract_name_near_title(lines, i, title)
                    
                    if name:
                        contacts.append({
                            "name": name,
                            "title": title,
                            "confidence": 0.7  # Medium confidence for web scraping
                        })
        
        return contacts
    
    def _extract_name_near_title(self, lines: List[str], title_index: int, title: str) -> Optional[str]:
        """Extract name that appears near a title mention"""
        
        # Check lines before and after the title
        search_range = range(max(0, title_index - 2), min(len(lines), title_index + 3))
        
        for idx in search_range:
            line = lines[idx].strip()
            
            # Simple name pattern: 2-3 words, starts with capital
            name_pattern = r'\b([A-Z][a-z]+ [A-Z][a-z]+(?:\s[A-Z][a-z]+)?)\b'
            names = re.findall(name_pattern, line)
            
            for name in names:
                # Avoid common false positives
                if not any(word in name.lower() for word in 
                          ['page', 'team', 'company', 'about', 'contact']):
                    return name
        
        return None
    
    def _calculate_email_confidence(self, email: str, content: str) -> float:
        """Calculate confidence score for found email"""
        confidence = 0.5  # Base confidence
        
        # Higher confidence if email appears multiple times
        occurrences = content.lower().count(email.lower())
        confidence += min(occurrences * 0.1, 0.3)
        
        # Higher confidence for executive domains
        if any(pattern in email for pattern in ['ceo@', 'cmo@', 'cto@']):
            confidence += 0.2
        
        # Lower confidence for generic emails
        if any(pattern in email for pattern in ['contact@', 'sales@', 'marketing@']):
            confidence -= 0.1
        
        return min(confidence, 1.0)
    
    def _rank_results(self, results: Dict) -> Dict:
        """Rank and sort results by confidence and relevance"""
        
        # Sort emails by confidence
        results["emails_found"].sort(key=lambda x: x["confidence"], reverse=True)
        
        # Sort contacts by confidence and title relevance
        results["contacts_found"].sort(key=lambda x: x["confidence"], reverse=True)
        
        # Add summary statistics
        results["summary"] = {
            "total_emails": len(results["emails_found"]),
            "high_confidence_emails": len([e for e in results["emails_found"] if e["confidence"] > 0.7]),
            "total_contacts": len(results["contacts_found"]),
            "pages_successfully_scraped": len(results["pages_scraped"])
        }
        
        return results

# Enhanced Waterfall Enrichment Tool with Web Scraping Fallback
class HybridEnrichmentTool(BaseTool):
    """
    Hybrid enrichment tool that combines Apollo API with web scraping fallback
    """
    name: str = "Hybrid Lead Enrichment"
    description: str = "Combines Apollo company data with web scraping contact discovery for comprehensive lead enrichment"
    apollo_tool: Optional[Any] = None
    web_scraper: Optional[Any] = None
    
    class Config:
        arbitrary_types_allowed = True
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        from tools import ApolloEnrichmentTool
        object.__setattr__(self, 'apollo_tool', ApolloEnrichmentTool())
        object.__setattr__(self, 'web_scraper', WebScrapingContactFinder())
    
    def _run(self, company_domain: str, target_titles: List[str] = None) -> str:
        """
        Perform hybrid enrichment: Apollo for company data + Web scraping for contacts
        """
        
        logging.info(f"🔄 Starting hybrid enrichment for {company_domain}")
        
        final_result = {
            "company_domain": company_domain,
            "company_data": None,
            "contact_data": None,
            "data_sources": [],
            "status": "success"
        }
        
        # Step 1: Get company data from Apollo
        try:
            logging.info("📊 Getting company data from Apollo...")
            apollo_result = self.apollo_tool._run(
                company_domain=company_domain,
                person_linkedin_url=None,  # Skip person API (not available on free plan)
                lead_priority="medium"
            )
            
            apollo_data = json.loads(apollo_result)
            
            if apollo_data.get("status") == "success":
                final_result["company_data"] = apollo_data.get("enrichment_data", {}).get("company_data")
                final_result["data_sources"].append("Apollo API")
                logging.info("✅ Apollo company data retrieved")
            else:
                logging.warning("⚠️ Apollo API failed, continuing with web scraping only")
                
        except Exception as e:
            logging.warning(f"Apollo enrichment failed: {e}")
        
        # Step 2: Get contact data from web scraping
        try:
            logging.info("🕷️ Searching for contacts via web scraping...")
            scraping_result = self.web_scraper._run(
                company_domain=company_domain,
                target_titles=target_titles or ["CEO", "CTO", "CMO", "VP of Marketing", "Head of Growth"]
            )
            
            scraping_data = json.loads(scraping_result)
            
            if scraping_data.get("status") == "success" and (
                scraping_data.get("emails_found") or scraping_data.get("contacts_found")
            ):
                final_result["contact_data"] = {
                    "emails": scraping_data.get("emails_found", []),
                    "contacts": scraping_data.get("contacts_found", []),
                    "summary": scraping_data.get("summary", {})
                }
                final_result["data_sources"].append("Web Scraping")
                logging.info("✅ Web scraping contact data retrieved")
            else:
                logging.warning("⚠️ Web scraping found no contacts")
                
        except Exception as e:
            logging.warning(f"Web scraping failed: {e}")
        
        # Step 3: Combine and format results
        final_result["enrichment_summary"] = {
            "has_company_data": final_result["company_data"] is not None,
            "has_contact_data": final_result["contact_data"] is not None,
            "total_emails_found": len(final_result.get("contact_data", {}).get("emails", [])),
            "total_contacts_found": len(final_result.get("contact_data", {}).get("contacts", [])),
            "data_sources_used": final_result["data_sources"]
        }
        
        logging.info(f"🎯 Hybrid enrichment completed: {len(final_result['data_sources'])} sources used")
        
        return json.dumps(final_result)