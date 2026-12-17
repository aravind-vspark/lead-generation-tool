// Lead Generation App - Frontend JavaScript

// API Configuration - Automatically detects environment (local or Render/custom domain)
const API_BASE_URL = (() => {
    const hostname = window.location.hostname;
    const params = new URLSearchParams(window.location.search);
    const override = params.get('apiBase') || localStorage.getItem('API_BASE_URL');
    if (override) {
        return override.replace(/\/$/, '');
    }
    
    // Local development
    if (hostname === 'localhost' || hostname === '127.0.0.1') {
        return 'http://localhost:8000/api';
    }
    
    // Production same-origin deployment (Render unified backend + frontend or custom domain)
    if (window.location.origin && window.location.origin.startsWith('http')) {
        return window.location.origin + '/api';
    }
    
    return '/api';
})();

console.log('API Base URL:', API_BASE_URL);  // Debug log

let authToken = null;
let currentUser = null;
let subscriptionTier = null;
let subscriptionData = null;

// ==================== UTILITY FUNCTIONS ====================

function showLoading() {
    document.getElementById('loadingSpinner').style.display = 'flex';
}

function hideLoading() {
    document.getElementById('loadingSpinner').style.display = 'none';
}

function showToast(message, type = 'info') {
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.innerHTML = `
        <i class="fas fa-${type === 'success' ? 'check-circle' : type === 'error' ? 'exclamation-circle' : 'info-circle'}"></i>
        <span>${message}</span>
    `;
    
    document.getElementById('toastContainer').appendChild(toast);
    
    setTimeout(() => {
        toast.remove();
    }, 5000);
}

function showPage(pageName) {
    // Hide all pages with class 'page-content'
    document.querySelectorAll('.page-content').forEach(page => {
        page.style.display = 'none';
    });
    
    // Show selected page
    const page = document.getElementById(`${pageName}Page`);
    if (page) {
        page.style.display = 'block';
    } else {
        console.error(`Page not found: ${pageName}Page`);
    }
    
    // Update nav links
    document.querySelectorAll('.nav-link').forEach(link => {
        link.classList.remove('active');
        if (link.dataset.page === pageName) {
            link.classList.add('active');
        }
    });
    
    // Load page data
    switch(pageName) {
        case 'dashboard':
            loadDashboardStats();
            loadOnboardingChecklist();
            break;
        case 'campaigns':
            loadCampaigns();
            break;
        case 'emailDrafts':
            loadDraftBatches();
            break;
        case 'autonomous':
            loadAutonomousWorkflows();
            break;
        case 'leads':
            loadLeads();
            break;
        case 'generate':
            preloadHybridFromProfile();
            break;
        case 'settings':
            loadWorkspaceProfile();
            loadSubscriptionStatus();
            loadEmailSettings();
            loadObservabilityAndSuppressions();
            break;
    }
}

async function apiRequest(endpoint, options = {}) {
    const headers = {
        'Content-Type': 'application/json',
        ...(authToken && { 'Authorization': `Bearer ${authToken}` })
    };
    
    try {
        const response = await fetch(`${API_BASE_URL}${endpoint}`, {
            ...options,
            headers: { ...headers, ...options.headers }
        });
        
        const data = await response.json();
        
        if (!response.ok) {
            throw new Error(data.detail || 'Request failed');
        }
        
        return data;
    } catch (error) {
        console.error('API Error:', error);
        throw error;
    }
}

// ==================== AUTHENTICATION ====================

document.getElementById('loginForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    showLoading();
    
    try {
        const email = document.getElementById('loginEmail').value;
        const password = document.getElementById('loginPassword').value;
        
        const response = await apiRequest('/auth/login', {
            method: 'POST',
            body: JSON.stringify({ email, password })
        });
        
        authToken = response.access_token;
        currentUser = response.user;
        localStorage.setItem('authToken', authToken);
        localStorage.setItem('currentUser', JSON.stringify(currentUser));
        
        // Check server-side subscription state before deciding the next page.
        await checkSubscriptionAndProceed();
        showToast('Welcome back!', 'success');
    } catch (error) {
        showToast(error.message || 'Login failed', 'error');
    } finally {
        hideLoading();
    }
});

document.getElementById('registerForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    showLoading();
    
    try {
        const fullName = document.getElementById('registerFullName').value;
        const email = document.getElementById('registerEmail').value;
        const company = document.getElementById('registerCompany').value;
        const password = document.getElementById('registerPassword').value;
        
        if (password.length < 8) {
            throw new Error('Password must be at least 8 characters');
        }
        
        const response = await apiRequest('/auth/register', {
            method: 'POST',
            body: JSON.stringify({
                full_name: fullName,
                email,
                company: company || null,
                password
            })
        });
        
        authToken = response.access_token;
        currentUser = response.user;
        localStorage.setItem('authToken', authToken);
        localStorage.setItem('currentUser', JSON.stringify(currentUser));
        
        showToast('Account created! Your Free Starter workspace is ready.', 'success');
        
        // Enter dashboard directly on Starter tier
        await checkSubscriptionAndProceed();
    } catch (error) {
        showToast(error.message || 'Registration failed', 'error');
    } finally {
        hideLoading();
    }
});

// ==================== SUBSCRIPTION FLOW ====================

function hasActiveSubscriptionTier(tier) {
    return ['starter', 'alpha', 'beta', 'premium'].includes(String(tier || '').toLowerCase());
}

async function startStarterTrial() {
    if (!currentUser || !authToken) {
        showToast('Please sign in first', 'error');
        return;
    }
    showLoading();
    try {
        const res = await apiRequest(`/subscribe?user_id=${currentUser.id}&subscription_tier=starter`, {
            method: 'POST'
        });
        persistCurrentUserAndSubscription(res.user || currentUser, res.subscription);
        showToast('Starter Trial activated! Welcome to your workspace.', 'success');
        showDashboard();
    } catch (err) {
        showToast('Could not activate Starter Trial: ' + err.message, 'error');
    } finally {
        hideLoading();
    }
}

function persistCurrentUserAndSubscription(user, subscription = null) {
    currentUser = user || currentUser;
    const tier = String(currentUser?.subscription_tier || subscription?.tier || 'free').toLowerCase();
    subscriptionTier = hasActiveSubscriptionTier(tier) ? tier : null;
    subscriptionData = subscription || (subscriptionTier ? { tier: subscriptionTier, status: 'active' } : null);
    if (currentUser) {
        localStorage.setItem('currentUser', JSON.stringify(currentUser));
    }
    if (subscriptionTier && subscriptionData) {
        localStorage.setItem('subscriptionTier', subscriptionTier);
        localStorage.setItem('subscriptionData', JSON.stringify(subscriptionData));
    } else {
        localStorage.removeItem('subscriptionTier');
        localStorage.removeItem('subscriptionData');
    }
}

async function checkSubscriptionAndProceed() {
    // Server is the source of truth. localStorage is only a cache.
    try {
        if (authToken) {
            const serverUser = await apiRequest('/auth/me');
            persistCurrentUserAndSubscription(serverUser);
        } else {
            persistCurrentUserAndSubscription(currentUser);
        }

        if (subscriptionTier) {
            showDashboard();
        } else {
            showSubscriptionPage();
        }
    } catch (error) {
        console.error('Error checking subscription:', error);
        persistCurrentUserAndSubscription(currentUser);
        if (subscriptionTier) {
            showDashboard();
        } else {
            showSubscriptionPage();
        }
    }
}

function showSubscriptionPage() {
    document.getElementById('loginPage').style.display = 'none';
    document.getElementById('registerPage').style.display = 'none';
    document.getElementById('mainDashboard').style.display = 'none';
    document.getElementById('subscriptionPage').style.display = 'block';
}

function selectSubscriptionTier(tier) {
    if (tier !== 'alpha' && tier !== 'beta') {
        showToast('Invalid tier selection', 'error');
        return;
    }
    
    const tierConfig = {
        'alpha': {
            name: 'ALPHA TIER',
            price: 799,
            monthly_limit: 1500,
            daily_batch: 50
        },
        'beta': {
            name: 'BETA TIER',
            price: 999,
            monthly_limit: 3000,
            daily_batch: 100
        }
    };
    
    const config = tierConfig[tier];
    
    // Show payment modal
    document.getElementById('paymentModal').style.display = 'flex';
    document.getElementById('tierDisplay').innerHTML = `Plan: <strong>${config.name}</strong><br>
        Monthly Limit: ${config.monthly_limit} emails | Daily Batch: ${config.daily_batch} emails`;
    document.getElementById('priceDisplay').innerHTML = `$${config.price}`;
    document.getElementById('totalDisplay').innerHTML = `$${config.price}`;
    
    // Store selected tier
    window.selectedTier = tier;
}

function closePaymentModal() {
    document.getElementById('paymentModal').style.display = 'none';
}

async function completePayment() {
    const cardName = document.getElementById('cardName').value;
    
    if (!cardName || cardName.trim() === '') {
        showToast('Please enter your name', 'error');
        return;
    }
    
    showLoading();
    
    try {
        const params = new URLSearchParams();
        params.append('user_id', currentUser.id);
        params.append('subscription_tier', window.selectedTier);
        
        const url = `${API_BASE_URL}/subscribe?${params.toString()}`;
        console.log('🔗 Calling subscription endpoint:', url);
        console.log('📊 Sending tier:', window.selectedTier, 'for user:', currentUser.id);
        
        const response = await fetch(url, {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${authToken}`,
                'Content-Type': 'application/json'
            }
        });
        
        console.log('📬 Response status:', response.status);
        
        const data = await response.json();
        console.log('📦 Response data:', data);
        
        if (!response.ok) {
            const errorMsg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail || 'Subscription failed. Please try again.');
            console.error('❌ Subscription error:', errorMsg);
            showToast(errorMsg, 'error');
            hideLoading();
            return;
        }
        
        if (data.status === 'success') {
            // Save subscription info
            persistCurrentUserAndSubscription(data.user || currentUser, data.subscription);
            
            console.log('✅ Subscription successful!');
            showToast(`Successfully subscribed to ${window.selectedTier.toUpperCase()} tier!`, 'success');
            
            // Close modals
            closePaymentModal();
            document.getElementById('subscriptionPage').style.display = 'none';
            
            // Show dashboard
            setTimeout(() => showDashboard(), 1000);
        } else {
            const msg = data.message || 'Payment failed. Please try again.';
            console.error('❌ Subscription failed:', msg);
            showToast(msg, 'error');
        }
    } catch (error) {
        console.error('💥 Payment error:', error);
        const errorMsg = typeof error === 'string' ? error : (error.message || 'Error processing payment');
        showToast(errorMsg, 'error');
    } finally {
        hideLoading();
    }
}

document.getElementById('showRegisterLink').addEventListener('click', (e) => {
    e.preventDefault();
    document.getElementById('loginPage').style.display = 'none';
    document.getElementById('registerPage').style.display = 'flex';
});

document.getElementById('showLoginLink').addEventListener('click', (e) => {
    e.preventDefault();
    document.getElementById('registerPage').style.display = 'none';
    document.getElementById('loginPage').style.display = 'flex';
});

document.getElementById('logoutBtn').addEventListener('click', () => {
    authToken = null;
    currentUser = null;
    localStorage.removeItem('authToken');
    localStorage.removeItem('currentUser');
    
    document.getElementById('mainDashboard').style.display = 'none';
    document.getElementById('loginPage').style.display = 'flex';
    showToast('Logged out successfully', 'info');
});

function showDashboard() {
    document.getElementById('loginPage').style.display = 'none';
    document.getElementById('registerPage').style.display = 'none';
    document.getElementById('subscriptionPage').style.display = 'none';
    document.getElementById('mainDashboard').style.display = 'block';
    
    document.getElementById('userEmail').textContent = currentUser.email;
    
    // Show subscription tier badge
    if (subscriptionTier) {
        const tierBadge = document.getElementById('tierBadge') || createTierBadge();
        tierBadge.textContent = subscriptionTier.toUpperCase() + ' TIER';
        tierBadge.className = `tier-badge tier-${subscriptionTier}`;
    }
    
    // Update pipeline visibility based on tier
    updatePipelineVisibility();
    
    showPage('dashboard');
}

function createTierBadge() {
    const badge = document.createElement('div');
    badge.id = 'tierBadge';
    badge.style.cssText = `
        position: absolute;
        top: 15px;
        right: 15px;
        padding: 6px 12px;
        border-radius: 20px;
        font-weight: 600;
        font-size: 12px;
    `;
    
    const header = document.querySelector('.dashboard-header') || document.querySelector('header');
    if (header) {
        header.style.position = 'relative';
        header.appendChild(badge);
    }
    
    return badge;
}

function updatePipelineVisibility() {
    // Alpha users: P1 + P2 visible, P3 locked
    // Beta users: All visible
    
    const p3Tab = document.querySelector('[data-pipeline="3"]');
    
    if (subscriptionTier === 'alpha') {
        // Hide P3 tab for Alpha users
        if (p3Tab) {
            p3Tab.style.display = 'none';
        }
    } else if (subscriptionTier === 'beta') {
        // Show P3 tab for Beta users
        if (p3Tab) {
            p3Tab.style.display = 'flex';
        }
    }
}

// ==================== DASHBOARD ====================

async function loadDashboardStats() {
    showLoading();
    try {
        const stats = await apiRequest('/dashboard/stats');
        
        document.getElementById('statTotalLeads').textContent = stats.total_leads;
        document.getElementById('statVerifiedLeads').textContent = stats.verified_leads;
        document.getElementById('statHotLeads').textContent = stats.hot_leads;
        document.getElementById('statCampaigns').textContent = stats.campaigns;
    } catch (error) {
        showToast('Failed to load dashboard stats', 'error');
    } finally {
        hideLoading();
    }
}

// ==================== GENERATE LEADS ====================
// (Legacy single-form removed — now using 3-tab pipeline system below)

function updatePreview() {
    // No-op: old preview panel was removed; kept as stub to avoid errors
}

// ==================== EMAIL SETTINGS ====================

// Email mode change handler
document.querySelectorAll('input[name="emailMode"]').forEach(radio => {
    radio.addEventListener('change', function() {
        const mode = this.value;
        const companySettings = document.getElementById('companyDomainSettings');
        const personalSettings = document.getElementById('personalEmailSettings');
        const personalSenderInfo = document.getElementById('personalSenderInfo');
        const gmailSettings = document.getElementById('gmailSettings');
        const sendgridSettings = document.getElementById('sendgridSettings');
        const smtpSettings = document.getElementById('smtpSettings');
        
        if (mode === 'company_domain') {
            companySettings.style.display = 'block';
            personalSettings.style.display = 'none';
            personalSenderInfo.style.display = 'none';
            gmailSettings.style.display = 'none';
            sendgridSettings.style.display = 'none';
            smtpSettings.style.display = 'none';
            
            // Clear personal fields required attribute
            document.getElementById('emailProvider').removeAttribute('required');
            document.getElementById('fromEmail').removeAttribute('required');
            
            // Set company fields required
            document.getElementById('userEmailPrefix').setAttribute('required', 'required');
        } else {
            companySettings.style.display = 'none';
            personalSettings.style.display = 'block';
            personalSenderInfo.style.display = 'block';
            
            // Clear company fields required attribute
            document.getElementById('userEmailPrefix').removeAttribute('required');
            
            // Set personal fields required
            document.getElementById('emailProvider').setAttribute('required', 'required');
            document.getElementById('fromEmail').setAttribute('required', 'required');
            
            // Trigger provider change to show correct section
            const provider = document.getElementById('emailProvider').value;
            if (provider) {
                document.getElementById('emailProvider').dispatchEvent(new Event('change'));
            }
        }
    });
});

// Email provider selector
document.getElementById('emailProvider')?.addEventListener('change', function() {
    const provider = this.value;
    document.getElementById('gmailSettings').style.display = provider === 'gmail' ? 'block' : 'none';
    document.getElementById('sendgridSettings').style.display = provider === 'sendgrid' ? 'block' : 'none';
    document.getElementById('smtpSettings').style.display = provider === 'smtp' ? 'block' : 'none';
    if (document.getElementById('smartleadSettings')) {
        document.getElementById('smartleadSettings').style.display = provider === 'smartlead' ? 'block' : 'none';
    }
    if (document.getElementById('instantlySettings')) {
        document.getElementById('instantlySettings').style.display = provider === 'instantly' ? 'block' : 'none';
    }
});

// Email settings form submission
document.getElementById('emailSettingsForm')?.addEventListener('submit', async function(e) {
    e.preventDefault();
    showLoading();
    
    try {
        const emailMode = document.querySelector('input[name="emailMode"]:checked').value;
        const settings = {
            email_mode: emailMode
        };
        
        if (emailMode === 'company_domain') {
            // Company domain mode
            settings.user_email_prefix = document.getElementById('userEmailPrefix').value;
            settings.from_name = document.getElementById('fromNameCompany').value || null;
        } else {
            // Personal email mode
            const provider = document.getElementById('emailProvider').value;
            settings.provider = provider;
            settings.from_email = document.getElementById('fromEmail').value;
            settings.from_name = document.getElementById('fromName').value || null;
            
            // Add provider-specific config
            if (provider === 'gmail') {
                settings.gmail_app_password = document.getElementById('gmailAppPassword').value;
            } else if (provider === 'sendgrid') {
                settings.sendgrid_api_key = document.getElementById('sendgridApiKey').value;
                settings.sendgrid_domain = document.getElementById('sendgridDomain').value || null;
            } else if (provider === 'smtp') {
                settings.smtp_host = document.getElementById('smtpHost').value;
                settings.smtp_port = parseInt(document.getElementById('smtpPort').value);
                settings.smtp_username = document.getElementById('smtpUsername').value;
                settings.smtp_password = document.getElementById('smtpPassword').value;
            } else if (provider === 'smartlead') {
                settings.smartlead_api_key = document.getElementById('smartleadApiKey')?.value || '';
                settings.smartlead_campaign_id = document.getElementById('smartleadCampaignId')?.value || '';
            } else if (provider === 'instantly') {
                settings.instantly_api_key = document.getElementById('instantlyApiKey')?.value || '';
                settings.instantly_campaign_id = document.getElementById('instantlyCampaignId')?.value || '';
            }
        }
        
        await apiRequest('/settings/email', {
            method: 'POST',
            body: JSON.stringify(settings)
        });
        
        showToast('Email settings saved successfully!', 'success');
    } catch (error) {
        showToast('Failed to save email settings', 'error');
    } finally {
        hideLoading();
    }
});

// ==================== SUBSCRIPTION MANAGEMENT ====================

// Load and display current subscription status in settings
async function loadSubscriptionStatus() {
    try {
        const response = await fetch(`${API_BASE_URL}/subscription/status?user_id=${currentUser.id}`, {
            headers: {
                'Authorization': `Bearer ${authToken}`
            }
        });
        
        const data = await response.json();
        
        if (response.ok && data.subscription) {
            persistCurrentUserAndSubscription(data.user || currentUser, data.subscription);
            const sub = data.subscription;
            const tierPrice = sub.tier === 'starter' ? 0 : (sub.tier === 'alpha' ? 799 : 999);
            
            // Update current tier display
            document.getElementById('currentTierDisplay').textContent = (sub.tier === 'starter' ? 'STARTER TRIAL' : sub.tier.toUpperCase() + ' TIER');
            document.getElementById('currentPriceDisplay').textContent = tierPrice === 0 ? 'Free ($0)' : `$${tierPrice}`;
            document.getElementById('subStatus').textContent = sub.status === 'active' ? '✅ Active' : '⏸️ ' + sub.status;
            document.getElementById('subEmailLimit').textContent = sub.monthly_email_limit.toLocaleString();
            document.getElementById('subExpires').textContent = new Date(sub.expires_at).toLocaleDateString();
            
            // Update pipeline status
            document.getElementById('pipelineStatus1').textContent = `✅ Pipeline 1: ${sub.pipeline_1_enabled ? 'Quality Verified Leads Enabled' : 'Disabled'}`;
            document.getElementById('pipelineStatus2').textContent = `✅ Pipeline 2: ${sub.pipeline_2_enabled ? 'Volume ABM Leads Enabled' : 'Disabled'}`;
            
            const p3Row = document.getElementById('pipeline3Row');
            if (sub.pipeline_3_enabled) {
                p3Row.innerHTML = '<i class="fas fa-check-circle" style="color: var(--accent-orange);"></i> <span id="pipelineStatus3">Pipeline 3: 150-250 Intent Leads (BETA)</span>';
            } else {
                p3Row.innerHTML = '<i class="fas fa-lock" style="color: var(--text-secondary);"></i> <span id="pipelineStatus3">Pipeline 3: Intent Discovery (Upgrade to BETA)</span>';
            }
            
            // Update button states
            const alphaPlanBtn = document.getElementById('alphaPlanBtn');
            const betaPlanBtn = document.getElementById('betaPlanBtn');
            
            if (sub.tier === 'starter') {
                alphaPlanBtn.textContent = 'UPGRADE TO ALPHA';
                alphaPlanBtn.disabled = false;
                alphaPlanBtn.style.background = 'var(--primary-green)';
                betaPlanBtn.textContent = 'UPGRADE TO BETA';
                betaPlanBtn.disabled = false;
                betaPlanBtn.style.background = 'var(--accent-orange)';
            } else if (sub.tier === 'alpha') {
                alphaPlanBtn.textContent = '✓ CURRENT PLAN';
                alphaPlanBtn.disabled = true;
                alphaPlanBtn.style.background = 'var(--text-secondary)';
                betaPlanBtn.textContent = 'UPGRADE TO BETA';
                betaPlanBtn.disabled = false;
                betaPlanBtn.style.background = 'var(--accent-orange)';
            } else {
                alphaPlanBtn.textContent = 'DOWNGRADE TO ALPHA';
                alphaPlanBtn.disabled = false;
                alphaPlanBtn.style.background = 'var(--primary-green)';
                betaPlanBtn.textContent = '✓ CURRENT PLAN';
                betaPlanBtn.disabled = true;
                betaPlanBtn.style.background = 'var(--text-secondary)';
            }
        }
    } catch (error) {
        console.error('Failed to load subscription status:', error);
    }
}

// Change subscription tier to alpha or beta
async function changeSubscriptionTier(newTier) {
    if (!currentUser) {
        showToast('Please login first', 'error');
        return;
    }
    
    showLoading();
    
    try {
        console.log(`🔄 Changing subscription from ${subscriptionTier} to ${newTier}`);
        
        const response = await fetch(`${API_BASE_URL}/subscription/upgrade`, {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${authToken}`,
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                user_id: currentUser.id,
                new_tier: newTier
            })
        });
        
        const data = await response.json();
        console.log('Upgrade response:', data);
        
        if (response.ok && data.status === 'success') {
            // Update local subscription info
            persistCurrentUserAndSubscription(data.user || currentUser, data.subscription);
            
            const action = newTier === 'beta' ? 'upgraded to BETA' : 'downgraded to ALPHA';
            showToast(`Successfully ${action} tier! 🎉`, 'success');
            
            // Refresh subscription display
            await loadSubscriptionStatus();
        } else {
            const errorMsg = data.detail || data.message || 'Failed to change subscription';
            showToast(errorMsg, 'error');
        }
    } catch (error) {
        console.error('Error changing subscription:', error);
        showToast('Error changing subscription: ' + error.message, 'error');
    } finally {
        hideLoading();
    }
}

// ==================== WORKSPACE PROFILE & ONBOARDING ====================

window.cachedWorkspaceProfile = null;

async function loadWorkspaceProfile() {
    try {
        const res = await apiRequest('/settings/profile');
        const p = res?.profile || {};
        window.cachedWorkspaceProfile = p;
        if (p.engagement_model) {
            window.currentEngagementModel = p.engagement_model;
        }
        if (document.getElementById('wpCompanyName')) {
            document.getElementById('wpCompanyName').value = p.company_name || '';
            document.getElementById('wpWebsiteUrl').value = p.website_url || '';
            document.getElementById('wpEngagementModel').value = p.engagement_model || 'custom_engineering';
            document.getElementById('wpBookingLink').value = p.booking_link || '';
            document.getElementById('wpValueProposition').value = p.value_proposition || '';
            document.getElementById('wpTargetLocations').value = p.target_locations || '';

            document.getElementById('wpApolloPreview').textContent = p.has_apollo_key ? `(Saved: ${p.apollo_key_preview})` : '';
            document.getElementById('wpSerperPreview').textContent = p.has_serper_key ? `(Saved: ${p.serper_key_preview})` : '';
            document.getElementById('wpOpenaiPreview').textContent = p.has_openai_key ? `(Saved: ${p.openai_key_preview})` : '';
            document.getElementById('wpGroqPreview').textContent = p.has_groq_key ? `(Saved: ${p.groq_key_preview})` : '';
        }
    } catch (err) {
        console.warn('Workspace profile load skipped:', err.message);
    }
}

document.getElementById('workspaceProfileForm')?.addEventListener('submit', async function(e) {
    e.preventDefault();
    showLoading();
    try {
        const payload = {
            company_name: document.getElementById('wpCompanyName')?.value?.trim() || '',
            website_url: document.getElementById('wpWebsiteUrl')?.value?.trim() || '',
            engagement_model: document.getElementById('wpEngagementModel')?.value || 'custom_engineering',
            booking_link: document.getElementById('wpBookingLink')?.value?.trim() || '',
            value_proposition: document.getElementById('wpValueProposition')?.value?.trim() || '',
            target_locations: document.getElementById('wpTargetLocations')?.value?.trim() || '',
            apollo_api_key: document.getElementById('wpApolloKey')?.value?.trim() || null,
            serper_api_key: document.getElementById('wpSerperKey')?.value?.trim() || null,
            openai_api_key: document.getElementById('wpOpenaiKey')?.value?.trim() || null,
            groq_api_key: document.getElementById('wpGroqKey')?.value?.trim() || null,
        };
        await apiRequest('/settings/profile', {
            method: 'POST',
            body: JSON.stringify(payload)
        });
        window.currentEngagementModel = payload.engagement_model;
        window.cachedWorkspaceProfile = payload;
        showToast('Workspace profile saved! AI drafts & Hybrid ICP will use your company context.', 'success');
        await loadWorkspaceProfile();
    } catch (err) {
        showToast('Failed to save workspace profile: ' + err.message, 'error');
    } finally {
        hideLoading();
    }
});

async function preloadHybridFromProfile() {
    if (!window.cachedWorkspaceProfile) {
        await loadWorkspaceProfile();
    }
    const p = window.cachedWorkspaceProfile;
    if (!p) return;
    const briefEl = document.getElementById('hybridCapabilityBrief');
    const urlEl = document.getElementById('hybridWebsiteUrl');
    const modelEl = document.getElementById('hybridEngagementModel');
    const locEl = document.getElementById('hybridLocations');
    if (briefEl && !briefEl.value && p.value_proposition) briefEl.value = p.value_proposition;
    if (urlEl && !urlEl.value && p.website_url) urlEl.value = p.website_url;
    if (modelEl && p.engagement_model) modelEl.value = p.engagement_model;
    if (locEl && !locEl.value && p.target_locations) locEl.value = p.target_locations;
}

async function loadOnboardingChecklist() {
    const card = document.getElementById('dashboardOnboardingChecklist');
    if (!card) return;
    try {
        const res = await apiRequest('/settings/onboarding-status');
        const steps = res?.steps || {};
        const count = res?.completed_count || 0;
        const total = res?.total_steps || 3;
        if (count >= total) {
            card.style.display = 'none';
            return;
        }
        card.style.display = 'block';
        const countEl = document.getElementById('onboardingProgressCount');
        if (countEl) countEl.textContent = count;

        const updateStepIcon = (id, done) => {
            const el = document.getElementById(id);
            if (!el) return;
            el.className = done ? 'fas fa-check-circle' : 'far fa-circle';
            el.style.color = done ? '#52b788' : 'var(--text-muted)';
        };
        updateStepIcon('onboardIconProfile', !!steps.profile_configured);
        updateStepIcon('onboardIconEmail', !!steps.email_configured);
        updateStepIcon('onboardIconLeads', !!steps.first_leads_generated);
    } catch (err) {
        console.warn('Onboarding status check skipped:', err.message);
    }
}

async function testEmailConnection() {
    const btn = document.getElementById('btnTestEmailConnection');
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Testing...';
    }
    try {
        const res = await apiRequest('/settings/email/test', {
            method: 'POST',
            body: JSON.stringify({})
        });
        showToast(res.message || 'Test email sent! Check your inbox.', 'success');
    } catch (err) {
        showToast('Email test failed: ' + err.message, 'error');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = '<i class="fas fa-paper-plane"></i> Send Test Email';
        }
    }
}

// Load email settings
async function loadEmailSettings() {
    try {
        const settings = await apiRequest('/settings/email');
        
        // Show company domain availability cleanly
        if (settings.company_domain_available !== undefined) {
            document.getElementById('companyDomainDisplay').textContent = settings.company_domain || 'yourcompany.com';
            const companyRadioLabel = document.getElementById('emailModeCompany')?.closest('label');
            if (!settings.company_domain_available) {
                document.getElementById('emailModeCompany').disabled = true;
                if (companyRadioLabel) companyRadioLabel.style.display = 'none';
                document.getElementById('emailModePersonal').checked = true;
                document.getElementById('emailModeHelp').innerHTML = 'Connect your own Gmail App Password, Custom SMTP, or SendGrid account to send live outreach.';
                document.getElementById('emailModeHelp').style.color = 'var(--text-secondary)';
            } else if (companyRadioLabel) {
                companyRadioLabel.style.display = 'flex';
            }
        }
        
        if (settings.configured) {
            // Set email mode
            if (settings.email_mode === 'company_domain' && settings.company_domain_available) {
                document.getElementById('emailModeCompany').checked = true;
                document.getElementById('userEmailPrefix').value = settings.user_email_prefix || '';
                document.getElementById('fromNameCompany').value = settings.from_name || '';
                document.getElementById('companyDomainDisplay').textContent = settings.company_domain;
            } else {
                document.getElementById('emailModePersonal').checked = true;
                document.getElementById('emailProvider').value = settings.provider || '';
                document.getElementById('fromEmail').value = settings.from_email || '';
                document.getElementById('fromName').value = settings.from_name || '';
                if (settings.smtp_host && document.getElementById('smtpHost')) {
                    document.getElementById('smtpHost').value = settings.smtp_host;
                }
                if (settings.smtp_port && document.getElementById('smtpPort')) {
                    document.getElementById('smtpPort').value = settings.smtp_port;
                }
                if (settings.smtp_username && document.getElementById('smtpUsername')) {
                    document.getElementById('smtpUsername').value = settings.smtp_username;
                }
                if (settings.smartlead_api_key && document.getElementById('smartleadApiKey')) {
                    document.getElementById('smartleadApiKey').placeholder = `Saved: ${settings.smartlead_api_key}`;
                }
                if (settings.smartlead_campaign_id && document.getElementById('smartleadCampaignId')) {
                    document.getElementById('smartleadCampaignId').value = settings.smartlead_campaign_id;
                }
                if (settings.instantly_api_key && document.getElementById('instantlyApiKey')) {
                    document.getElementById('instantlyApiKey').placeholder = `Saved: ${settings.instantly_api_key}`;
                }
                if (settings.instantly_campaign_id && document.getElementById('instantlyCampaignId')) {
                    document.getElementById('instantlyCampaignId').value = settings.instantly_campaign_id;
                }
                if (settings.gmail_app_password_preview && document.getElementById('gmailAppPassword')) {
                    document.getElementById('gmailAppPassword').placeholder = `Saved: ${settings.gmail_app_password_preview}`;
                }
                if (settings.sendgrid_api_key_preview && document.getElementById('sendgridApiKey')) {
                    document.getElementById('sendgridApiKey').placeholder = `Saved: ${settings.sendgrid_api_key_preview}`;
                }
                if (settings.smtp_password_preview && document.getElementById('smtpPassword')) {
                    document.getElementById('smtpPassword').placeholder = `Saved: ${settings.smtp_password_preview}`;
                }
            }
            
            // Trigger mode change to show correct sections
            document.querySelector('input[name="emailMode"]:checked')?.dispatchEvent(new Event('change'));
        }
    } catch (error) {
        console.error('Failed to load email settings:', error);
    }
}



// Send email to lead

// Domain Deliverability Health Check
document.getElementById('btnCheckDeliverability')?.addEventListener('click', async function() {
    const fromEmail = document.getElementById('fromEmail')?.value || '';
    const domainInput = prompt('Enter sending domain or email address to check deliverability health:', fromEmail || 'yourcompany.com');
    if (!domainInput) return;

    const resDiv = document.getElementById('deliverabilityResult');
    resDiv.style.display = 'block';
    resDiv.innerHTML = '<div style="color:var(--text-muted);"><i class="fas fa-spinner fa-spin"></i> Checking SPF, DKIM, DMARC, and MX DNS records...</div>';

    try {
        const report = await apiRequest('/deliverability/check-domain', {
            method: 'POST',
            body: JSON.stringify({ domain: domainInput })
        });

        const scoreColor = report.score >= 80 ? '#10b981' : report.score >= 50 ? '#f59e0b' : '#ef4444';
        const statusBadge = report.status === 'ready' 
            ? '<span style="color:#10b981;font-weight:bold;">READY FOR OUTREACH</span>'
            : report.status === 'needs_attention'
                ? '<span style="color:#f59e0b;font-weight:bold;">NEEDS ATTENTION</span>'
                : '<span style="color:#ef4444;font-weight:bold;">HIGH RISK OF SPAM</span>';

        const recsHtml = (report.recommendations || []).map(r => `<li>${escapeHtml(r)}</li>`).join('');

        resDiv.innerHTML = `
            <div style="background:rgba(0,0,0,0.25);border:1px solid rgba(255,255,255,0.1);padding:14px;border-radius:6px;">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
                    <strong>Domain: <code>${escapeHtml(report.domain)}</code></strong>
                    <span style="font-size:18px;font-weight:bold;color:${scoreColor};">${report.score}/100</span>
                </div>
                <div style="font-size:13px;margin-bottom:8px;">Status: ${statusBadge}</div>
                <div style="display:grid;grid-template-columns:repeat(3, 1fr);gap:8px;font-size:12px;margin-bottom:10px;">
                    <div style="background:rgba(255,255,255,0.03);padding:6px;border-radius:4px;">
                        <strong>SPF:</strong> ${report.checks?.spf?.passed ? '✅ Passed' : '❌ Missing'}
                    </div>
                    <div style="background:rgba(255,255,255,0.03);padding:6px;border-radius:4px;">
                        <strong>DMARC:</strong> ${report.checks?.dmarc?.passed ? '✅ Passed' : '❌ Missing'}
                    </div>
                    <div style="background:rgba(255,255,255,0.03);padding:6px;border-radius:4px;">
                        <strong>MX:</strong> ${report.checks?.mx?.passed ? '✅ Passed' : '❌ Missing'}
                    </div>
                </div>
                ${recsHtml ? `<ul style="margin:6px 0 0 18px;font-size:12px;color:var(--text-secondary);">${recsHtml}</ul>` : ''}
            </div>
        `;
    } catch (err) {
        resDiv.innerHTML = `<div style="color:var(--accent-red);font-size:13px;"><i class="fas fa-exclamation-circle"></i> Check failed: ${escapeHtml(err.message)}</div>`;
    }
});

async function sendEmailToLead(leadId) {
    if (!confirm('Send the personalized email to this lead?')) return;
    
    try {
        showLoading();
        await apiRequest(`/leads/${leadId}/send-email`, {
            method: 'POST',
            body: JSON.stringify({ lead_id: leadId })
        });
        
        hideLoading();
        showToast('Email sent successfully!', 'success');
        
        // Reload leads to show updated status
        loadLeads();
    } catch (error) {
        hideLoading();
        if (error.message.includes('not configured')) {
            showToast('Please configure email settings first!', 'error');
            showPage('settings');
        } else {
            showToast(error.message || 'Failed to send email', 'error');
        }
    }
}

// ==================== NAV LINKS ====================

async function loadCampaigns() {
    showLoading();
    try {
        const campaigns = await apiRequest('/campaigns');
        
        const campaignsList = document.getElementById('campaignsList');
        
        if (campaigns.length === 0) {
            campaignsList.innerHTML = `
                <div style="text-align: center; padding: 60px; color: var(--gray);">
                    <i class="fas fa-bullhorn" style="font-size: 48px; margin-bottom: 16px; opacity: 0.3;"></i>
                    <h3>No campaigns yet</h3>
                    <p>Start by generating your first batch of leads</p>
                    <button class="btn btn-primary" onclick="showPage('generate')" style="margin-top: 20px;">
                        <i class="fas fa-magic"></i> Generate Leads
                    </button>
                </div>
            `;
            return;
        }
        
        campaignsList.innerHTML = campaigns.map(campaign => `
            <div class="campaign-card">
                <div class="campaign-header">
                    <div class="campaign-title">
                        <h3>${escapeHtml(campaign.name || 'Untitled Campaign')}</h3>
                        <p>Created: ${escapeHtml(new Date(campaign.created_at).toLocaleDateString())}</p>
                    </div>
                    <span class="campaign-status status-${escapeAttr(campaign.status || 'draft')}">${escapeHtml(campaign.status || 'draft')}</span>
                </div>
                <div class="campaign-details">
                    <div class="detail-item">
                        <i class="fas fa-users"></i>
                        <span>${Number(campaign.leads_count || 0)} leads</span>
                    </div>
                </div>
            </div>
        `).join('');
    } catch (error) {
        showToast('Failed to load campaigns', 'error');
    } finally {
        hideLoading();
    }
}

// ==================== LEADS ====================

let currentLeadStatus = 'all';

document.querySelectorAll('.filter-btn').forEach(btn => {
    btn.addEventListener('click', function() {
        document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
        this.classList.add('active');
        currentLeadStatus = this.dataset.status;
        loadLeads();
    });
});

async function loadLeads() {
    await loadPipelineStatus();

    // Route to appropriate pipeline based on current tab
    if (currentPipelineTab === 'verified') {
        await loadVerifiedLeads();
    } else if (currentPipelineTab === 'volume') {
        await loadVolumeLeads();
    } else if (currentPipelineTab === 'intent') {
        await loadIntentLeads();
    }
}

// View email preview
function viewEmailPreview(leadId) {
    // Find the lead
    apiRequest(`/leads`).then(response => {
        const lead = response.leads.find(l => l.id === leadId);
        if (lead && lead.email_body) {
            // Create modal to show email preview
            const modal = document.createElement('div');
            modal.style.cssText = 'position: fixed; top: 0; left: 0; right: 0; bottom: 0; background: rgba(0,0,0,0.8); z-index: 10000; display: flex; align-items: center; justify-content: center; padding: 20px;';
            modal.innerHTML = `
                <div style="background: var(--bg-card); border-radius: var(--border-radius); padding: 40px; max-width: 700px; width: 100%; max-height: 80vh; overflow-y: auto; border: 1px solid var(--border-color);">
                    <h2 style="color: var(--text-primary); margin-bottom: 20px;">
                        <i class="fas fa-envelope"></i> Email Preview
                    </h2>
                    <div style="margin-bottom: 20px;">
                        <strong style="color: var(--accent-yellow);">To:</strong> 
                        <span style="color: var(--text-primary);">${escapeHtml(lead.email || '')}</span>
                    </div>
                    <div style="margin-bottom: 20px;">
                        <strong style="color: var(--accent-yellow);">Subject:</strong> 
                        <span style="color: var(--text-primary);">${escapeHtml(lead.email_subject || 'No subject')}</span>
                    </div>
                    <div style="padding: 20px; background: var(--bg-darker); border-radius: 8px; border: 1px solid var(--border-color); color: var(--text-secondary); line-height: 1.6;">
                        ${escapeHtml(lead.email_body || '').replace(/\n/g, '<br>')}
                    </div>
                    <button class="btn btn-secondary" onclick="this.parentElement.parentElement.remove()" style="margin-top: 20px; width: 100%;">
                        Close
                    </button>
                </div>
            `;
            document.body.appendChild(modal);
            modal.addEventListener('click', (e) => {
                if (e.target === modal) modal.remove();
            });
        }
    });
}

// ==================== EMAIL RESPONSES ====================

async function checkResponses() {
    showLoading();
    showToast('Scanning cadence sequences & email responses...', 'info');
    
    try {
        const response = await apiRequest('/responses/check', {
            method: 'POST'
        });
        
        const activeCadence = response.active_cadence_leads || 0;
        const followupsDue = response.followups_due || 0;
        const awaiting = response.replies_processed || 0;
        
        let msg = '';
        if (activeCadence === 0) {
            msg = 'No active outreach sequences yet. Generate leads and launch cadence first.';
            showToast(msg, 'info');
        } else {
            msg = `${activeCadence} active sequences | ${awaiting} awaiting reply | ${followupsDue} follow-ups queued`;
            showToast(msg, 'success');
        }
        
        if (response.note) {
            console.log('Cadence note:', response.note);
        }
        
        // Refresh dashboard
        loadDashboardStats();
    } catch (error) {
        const errMsg = error.message || 'Unknown error';
        showToast('Response check failed: ' + errMsg, 'error');
        console.error('checkResponses error:', error);
    } finally {
        hideLoading();
    }
}

// ==================== DUAL PIPELINE FUNCTIONS ====================

// Tab switching for Pipeline 1 (Verified), Pipeline 2 (Volume), and Pipeline 3 (Intent)
let currentPipelineTab = 'verified';

document.querySelectorAll('.pipeline-tab').forEach(tab => {
    tab.addEventListener('click', function() {
        // Check if P3 is locked for Alpha users
        if (this.dataset.pipeline === 'intent' && subscriptionTier === 'alpha') {
            showToast('Upgrade to BETA tier to unlock Pipeline 3 - Intent-Based Discovery', 'info');
            return;
        }
        
        document.querySelectorAll('.pipeline-tab').forEach(t => t.classList.remove('active'));
        this.classList.add('active');
        currentPipelineTab = this.dataset.pipeline;
        loadPipelineStatus();
        
        if (currentPipelineTab === 'verified') {
            loadVerifiedLeads();
        } else if (currentPipelineTab === 'volume') {
            loadVolumeLeads();
        } else if (currentPipelineTab === 'intent') {
            loadIntentLeads();
        }
    });
});

async function loadVerifiedLeads() {
    showLoading();
    try {
        const response = await apiRequest('/leads/verified');
        const leads = response.leads || [];
        
        const leadsList = document.getElementById('leadsList');
        
        if (leads.length === 0) {
            leadsList.innerHTML = `
                <div style="text-align: center; padding: 60px; color: var(--gray);">
                    <i class="fas fa-check-circle" style="font-size: 48px; margin-bottom: 16px; opacity: 0.3;"></i>
                    <h3>No Verified Leads Yet</h3>
                    <p>Generate leads to populate Pipeline 1 (Quality)</p>
                </div>
            `;
            return;
        }
        
        leadsList.innerHTML = leads.map(lead => `
            <div class="lead-card">
                <div class="lead-header">
                    <div class="lead-title">
                        <h3>${escapeHtml(lead.company_name || lead.company || 'N/A')}</h3>
                        <p>${escapeHtml(lead.decision_maker?.name || 'Contact not found')} ${lead.decision_maker?.title ? '• ' + escapeHtml(lead.decision_maker.title) : ''}</p>
                        <span style="font-size: 12px; color: var(--accent-green); margin-top: 4px;">
                            <i class="fas fa-globe"></i> ${escapeHtml(lead.source || 'Verified')}
                        </span>
                    </div>
                    <span class="lead-status status-${escapeAttr(lead.status || 'generated')}">${escapeHtml(String(lead.status || 'generated').replace(/_/g, ' '))}</span>
                </div>
                <div class="lead-details">
                    ${lead.decision_maker?.email ? `
                        <div class="detail-item">
                            <i class="fas fa-envelope"></i>
                            <span>${escapeHtml(lead.decision_maker.email)}</span>
                        </div>
                    ` : ''}
                    ${safeExternalUrl(lead.decision_maker?.linkedin_url) ? `
                        <div class="detail-item">
                            <i class="fab fa-linkedin"></i>
                            <a href="${escapeAttr(safeExternalUrl(lead.decision_maker.linkedin_url))}" target="_blank" rel="noopener noreferrer">LinkedIn</a>
                        </div>
                    ` : ''}
                    ${lead.signal_type ? `
                        <div class="detail-item">
                            <i class="fas fa-bolt"></i>
                            <span>${escapeHtml(formatActionLabel(lead.signal_type))}</span>
                        </div>
                    ` : ''}
                    <div class="detail-item">
                        <i class="fas fa-star"></i>
                        <span>Score: ${Number(lead.priority_score || 0)}/100</span>
                    </div>
                </div>
                ${lead.deal_brief?.why_now_trigger ? `
                    <div style="margin-top:10px;padding:8px 10px;border-left:3px solid #10b981;background:rgba(16,185,129,0.06);font-size:12px;color:var(--text-secondary);">
                        <strong>Why Now (${escapeHtml(lead.deal_brief.outreach_readiness || 'READY')}):</strong> ${escapeHtml(lead.deal_brief.why_now_trigger)}
                    </div>
                ` : ''}
                ${lead.email_sent ? `
                    <div style="margin-top: 12px; padding: 8px 12px; background: var(--accent-green); border-radius: 4px; color: white; font-size: 12px; text-align: center;">
                        <i class="fas fa-check"></i> Email Sent
                    </div>
                ` : ''}
            </div>
        `).join('');
    } catch (error) {
        showToast('Failed to load verified leads', 'error');
        console.error(error);
    } finally {
        hideLoading();
    }
}

async function loadVolumeLeads() {
    showLoading();
    try {
        const response = await apiRequest('/leads/volume');
        const leads = response.leads || [];
        
        const leadsList = document.getElementById('leadsList');
        
        if (leads.length === 0) {
            leadsList.innerHTML = `
                <div style="text-align: center; padding: 60px; color: var(--gray);">
                    <i class="fas fa-layer-group" style="font-size: 48px; margin-bottom: 16px; opacity: 0.3;"></i>
                    <h3>No Volume Leads Yet</h3>
                    <p>Generate leads to populate Pipeline 2 (Volume) - will be batch sent daily</p>
                </div>
            `;
            return;
        }
        
        leadsList.innerHTML = leads.map(lead => `
            <div class="lead-card">
                <div class="lead-header">
                    <div class="lead-title">
                        <h3>${escapeHtml(lead.company_name || lead.company || 'N/A')}</h3>
                        <p>${escapeHtml(lead.decision_maker?.name || 'Contact not found')} ${lead.decision_maker?.title ? '• ' + escapeHtml(lead.decision_maker.title) : ''}</p>
                        <span style="font-size: 12px; color: var(--accent-blue); margin-top: 4px;">
                            <i class="fas fa-diamond"></i> ${escapeHtml(lead.source || 'Volume')}
                        </span>
                    </div>
                    <span class="lead-status status-${escapeAttr(lead.status || 'generated')}">${escapeHtml(String(lead.status || 'generated').replace(/_/g, ' '))}</span>
                </div>
                <div class="lead-details">
                    ${lead.decision_maker?.email ? `
                        <div class="detail-item">
                            <i class="fas fa-envelope"></i>
                            <span>${escapeHtml(lead.decision_maker.email)}</span>
                        </div>
                    ` : ''}
                    ${safeExternalUrl(lead.decision_maker?.linkedin_url) ? `
                        <div class="detail-item">
                            <i class="fab fa-linkedin"></i>
                            <a href="${escapeAttr(safeExternalUrl(lead.decision_maker.linkedin_url))}" target="_blank" rel="noopener noreferrer">LinkedIn</a>
                        </div>
                    ` : ''}
                    ${lead.batch_info ? `
                        <div class="detail-item">
                            <i class="fas fa-layer-group"></i>
                            <span>${escapeHtml(lead.batch_info)}</span>
                        </div>
                    ` : ''}
                </div>
            </div>
        `).join('');
    } catch (error) {
        showToast('Failed to load volume leads', 'error');
        console.error(error);
    } finally {
        hideLoading();
    }
}

async function loadIntentLeads() {
    showLoading();
    try {
        const response = await apiRequest('/leads/pipeline3');
        const leads = response.leads || [];
        
        const leadsList = document.getElementById('leadsList');
        
        if (leads.length === 0) {
            leadsList.innerHTML = `
                <div style="text-align: center; padding: 60px; color: var(--gray);">
                    <i class="fas fa-lightbulb" style="font-size: 48px; margin-bottom: 16px; opacity: 0.3;"></i>
                    <h3>No Intent Leads Yet</h3>
                    <p>Generate leads to populate Pipeline 3 (Intent-Based Discovery)</p>
                </div>
            `;
            return;
        }
        
        leadsList.innerHTML = leads.map(lead => `
            <div class="lead-card">
                <div class="lead-header">
                    <div class="lead-title">
                        <h3>${escapeHtml(lead.company_name || lead.company || 'N/A')}</h3>
                        <p>${escapeHtml(lead.contact_name || 'Contact not found')} ${lead.contact_title ? '• ' + escapeHtml(lead.contact_title) : ''}</p>
                        <span style="font-size: 12px; color: var(--accent-orange); margin-top: 4px;">
                            <i class="fas fa-fire"></i> Intent Score: ${Number(lead.intent_score || lead.revenue_score || lead.priority_score || 0).toFixed(1)}
                        </span>
                    </div>
                    <span class="lead-status status-hot">High Intent</span>
                </div>
                <div class="lead-details">
                    ${(lead.email || lead.decision_maker?.email) ? `
                        <div class="detail-item">
                            <i class="fas fa-envelope"></i>
                            <span>${escapeHtml(lead.email || lead.decision_maker?.email)}</span>
                        </div>
                    ` : ''}
                    ${safeExternalUrl(lead.linkedin_url || lead.decision_maker?.linkedin_url) ? `
                        <div class="detail-item">
                            <i class="fab fa-linkedin"></i>
                            <a href="${escapeAttr(safeExternalUrl(lead.linkedin_url || lead.decision_maker?.linkedin_url))}" target="_blank" rel="noopener noreferrer">LinkedIn</a>
                        </div>
                    ` : ''}
                    ${lead.linkedin_post_context ? `
                        <div class="detail-item">
                            <i class="fas fa-quote-left"></i>
                            <span style="font-style: italic; color: var(--text-secondary);">"${escapeHtml(String(lead.linkedin_post_context).substring(0, 80))}..."</span>
                        </div>
                    ` : ''}
                    ${lead.engagement_metrics ? `
                        <div class="detail-item">
                            <i class="fas fa-comments"></i>
                            <span>${Number(lead.engagement_metrics.likes || 0)} likes, ${Number(lead.engagement_metrics.comments || 0)} comments</span>
                        </div>
                    ` : ''}
                </div>
            </div>
        `).join('');
    } catch (error) {
        showToast('Failed to load intent leads', 'error');
        console.error(error);
    } finally {
        hideLoading();
    }
}

function showUpgradeModal() {
    const modal = document.createElement('div');
    modal.style.cssText = `
        position: fixed;
        top: 0;
        left: 0;
        right: 0;
        bottom: 0;
        background: rgba(0, 0, 0, 0.7);
        display: flex;
        align-items: center;
        justify-content: center;
        z-index: 9999;
    `;
    
    modal.innerHTML = `
        <div style="background: var(--bg-card); padding: 40px; border-radius: 16px; max-width: 450px; border: 2px solid var(--accent-orange);">
            <h2 style="color: var(--accent-orange); margin-bottom: 16px;">
                <i class="fas fa-star"></i> Unlock Pipeline 3
            </h2>
            <p style="color: var(--text-secondary); margin-bottom: 20px;">
                Pipeline 3 (Intent-Based Discovery) is exclusively available with the BETA subscription tier. Upgrade now to unlock high-intent leads from LinkedIn discussions.
            </p>
            <div style="background: var(--bg-darker); padding: 16px; border-radius: 12px; margin-bottom: 20px;">
                <h4 style="color: var(--accent-yellow); margin-bottom: 12px;">BETA Tier Benefits:</h4>
                <ul style="list-style: none; color: var(--text-secondary); font-size: 14px;">
                    <li><i class="fas fa-check" style="color: var(--accent-orange); margin-right: 8px;"></i>Pipeline 1: 10 Premium Leads/month</li>
                    <li><i class="fas fa-check" style="color: var(--accent-orange); margin-right: 8px;"></i>Pipeline 2: 400-500 Volume Leads/month</li>
                    <li><i class="fas fa-check" style="color: var(--accent-orange); margin-right: 8px;"></i>Pipeline 3: 150-250 Intent Leads/month</li>
                    <li><i class="fas fa-check" style="color: var(--accent-orange); margin-right: 8px;"></i>3,000 emails/month</li>
                    <li><i class="fas fa-check" style="color: var(--accent-orange); margin-right: 8px;"></i>Priority Support</li>
                </ul>
            </div>
            <div style="display: flex; gap: 12px;">
                <button onclick="this.closest('[style*=position]').remove();" style="flex: 1; padding: 12px; background: var(--bg-darker); border: 1px solid var(--border-color); border-radius: 8px; color: var(--text-primary); cursor: pointer; font-weight: 600;">
                    Not Now
                </button>
                <button onclick="showSubscriptionPage(); this.closest('[style*=position]').remove();" style="flex: 1; padding: 12px; background: var(--accent-orange); border: none; border-radius: 8px; color: #050A0F; cursor: pointer; font-weight: 600;">
                    <i class="fas fa-arrow-up"></i> Upgrade Now
                </button>
            </div>
        </div>
    `;
    
    document.body.appendChild(modal);
}

async function loadPipelineStatus() {
    try {
        const status = await apiRequest('/pipeline/status');
        
        // Update dashboard with pipeline metrics
        const p1Count = status.pipeline1?.total_leads || 0;
        const p2Count = status.pipeline2?.total_leads || 0;
        const p3Count = status.pipeline3?.total_leads || 0;
        
        document.getElementById('verifiedLeadsCount').textContent = p1Count;
        const volumeCountEl = document.getElementById('volumeLeadsCount');
        if (volumeCountEl) volumeCountEl.textContent = p2Count;
        const intentCountEl = document.getElementById('intentLeadsCount');
        if (intentCountEl) intentCountEl.textContent = p3Count;
        
        // Show batch schedule if there are queued emails
        if (p2Count > 0) {
            const queueStatus = await apiRequest('/queue/status');
            const batchCount = queueStatus.queue_status?.daily_breakdown?.length || 0;
            document.getElementById('batchesScheduled').textContent = batchCount;
        }
    } catch (error) {
        console.error('Failed to load pipeline status:', error);
    }
}

// ==================== NAV LINKS ====================

document.querySelectorAll('.nav-link').forEach(link => {
    link.addEventListener('click', function(e) {
        e.preventDefault();
        const page = this.dataset.page;
        showPage(page);
    });
});

// ==================== INITIALIZATION ====================

window.addEventListener('DOMContentLoaded', async () => {
    // Check for saved auth token and validate it against the backend
    const savedToken = localStorage.getItem('authToken');
    const savedUser = localStorage.getItem('currentUser');
    
    if (savedToken) {
        // Validate the token is still valid
        try {
            const res = await fetch(`${API_BASE_URL}/auth/me`, {
                headers: { 'Authorization': `Bearer ${savedToken}` }
            });
            if (res.ok) {
                authToken = savedToken;
                currentUser = await res.json();
                persistCurrentUserAndSubscription(currentUser);
                await checkSubscriptionAndProceed();
            } else {
                // Token expired or invalid — clear and show login
                localStorage.removeItem('authToken');
                localStorage.removeItem('currentUser');
                localStorage.removeItem('subscriptionTier');
                localStorage.removeItem('subscriptionData');
                document.getElementById('loginPage').style.display = 'flex';
            }
        } catch (err) {
            // Backend unreachable — show login
            console.error('Token validation failed:', err);
            localStorage.removeItem('authToken');
            localStorage.removeItem('currentUser');
            document.getElementById('loginPage').style.display = 'flex';
        }
    } else {
        document.getElementById('loginPage').style.display = 'flex';
    }
    
    // Initialize preview
    updatePreview();
    syncAutopilotOptions();
});
// ==================== PIPELINE EXECUTION (NEW 3-TAB SYSTEM) ====================

let currentJobId = null;
let currentJobContext = null;
let statusPollInterval = null;
let currentAutonomousWorkflow = null;

// ── Hybrid Offering & ICP Synthesizer ──────────────────────────────────────
window.lastHybridSynthesis = null;
window.currentEngagementModel = 'custom_engineering';

async function runHybridSynthesis() {
    const brief = document.getElementById('hybridCapabilityBrief')?.value?.trim();
    const model = document.getElementById('hybridEngagementModel')?.value || 'custom_engineering';
    const website = document.getElementById('hybridWebsiteUrl')?.value?.trim() || '';
    const locations = document.getElementById('hybridLocations')?.value?.trim() || '';
    const btn = document.getElementById('btnRunHybridSynthesis');
    const statusMsg = document.getElementById('hybridStatusMsg');

    if (!brief && !website) {
        showToast('Please provide either what your team builds/sells or your website URL.', 'warning');
        return;
    }

    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Synthesizing Adaptive Strategy...';
    }
    if (statusMsg) statusMsg.textContent = 'Analyzing capabilities & mapping buying committee...';

    try {
        const payload = {
            capability_brief: brief,
            engagement_model: model,
            website_url: website,
            target_locations: locations
        };

        const result = await apiRequest('/icp/hybrid-synthesize', {
            method: 'POST',
            body: JSON.stringify(payload)
        });

        if (!result || result.status !== 'success') {
            throw new Error(result?.message || 'Synthesis failed to generate configuration');
        }

        window.lastHybridSynthesis = result;
        window.currentEngagementModel = result.engagement_model || model;

        // Render in Result Drawer
        const drawer = document.getElementById('hybridResultDrawer');
        if (drawer) {
            const badgeModel = document.getElementById('hybridBadgeModel');
            if (badgeModel) badgeModel.textContent = result.engagement_model_label || model;
            
            const badgePipe = document.getElementById('hybridBadgePipeline');
            if (badgePipe) {
                const recPipe = (result.recommended_pipeline || 'pipeline1').toUpperCase();
                badgePipe.textContent = `Recommended: ${recPipe}`;
            }
            
            const resTopic = document.getElementById('hybridResTopic');
            if (resTopic) resTopic.textContent = result.topic || 'Custom Engineering';
            
            const resInd = document.getElementById('hybridResIndustries');
            if (resInd) resInd.textContent = result.target_industries || 'B2B Technology';
            
            const committee = result.buying_committee || {};
            const resEcon = document.getElementById('hybridResEconBuyer');
            if (resEcon) resEcon.textContent = committee.economic_buyer || 'VP / C-Level';
            const resTech = document.getElementById('hybridResTechBuyer');
            if (resTech) resTech.textContent = committee.technical_evaluator || 'CTO / Lead Architect';
            const resOps = document.getElementById('hybridResOpsBuyer');
            if (resOps) resOps.textContent = committee.operational_lead || 'Director of Operations';
            
            const resPitch = document.getElementById('hybridResPitch');
            if (resPitch) resPitch.textContent = `"${result.pitch_angle || result.value_proposition || ''}"`;
            
            drawer.style.display = 'block';
        }

        // Auto-apply to the recommended pipeline tab
        const tabKey = result.recommended_pipeline === 'pipeline2' ? 'volume' : (result.recommended_pipeline === 'pipeline3' ? 'intent' : 'verified');
        applyHybridToPipeline(tabKey);

        showToast(`Synthesized! Auto-configured for ${result.engagement_model_label || model}`, 'success');
        if (statusMsg) statusMsg.textContent = 'Strategy ready & populated into pipeline form.';
    } catch (err) {
        console.error('Hybrid synthesis error:', err);
        showToast('Synthesis error: ' + err.message, 'danger');
        if (statusMsg) statusMsg.textContent = 'Synthesis error: ' + err.message;
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = '<i class="fas fa-brain"></i> Synthesize Strategy & Auto-Fill Pipeline';
        }
    }
}

function applyHybridToPipeline(pipelineType) {
    switchPipelineTab(pipelineType);

    const data = window.lastHybridSynthesis;
    if (!data) return;

    if (pipelineType === 'verified') {
        const p1 = data.pipelines?.pipeline1 || {};
        if (document.getElementById('p1Topic')) document.getElementById('p1Topic').value = p1.topic || data.topic || '';
        if (document.getElementById('p1Domains')) document.getElementById('p1Domains').value = p1.domains || data.target_industries || '';
        if (document.getElementById('p1Locations')) document.getElementById('p1Locations').value = p1.locations || data.target_locations || '';
        if (document.getElementById('p1Titles')) document.getElementById('p1Titles').value = p1.titles || data.target_titles || '';
        if (document.getElementById('p1NumCompanies')) document.getElementById('p1NumCompanies').value = p1.num_companies || 5;
    } else if (pipelineType === 'volume') {
        const p2 = data.pipelines?.pipeline2 || {};
        if (document.getElementById('p2Topic')) document.getElementById('p2Topic').value = p2.topic || data.topic || '';
        if (document.getElementById('p2Domains')) document.getElementById('p2Domains').value = p2.domains || data.target_industries || '';
        if (document.getElementById('p2Locations')) document.getElementById('p2Locations').value = p2.locations || data.target_locations || '';
        if (document.getElementById('p2Titles')) document.getElementById('p2Titles').value = p2.titles || data.target_titles || '';
        if (document.getElementById('p2NumLeads')) document.getElementById('p2NumLeads').value = p2.num_leads || 100;
    } else if (pipelineType === 'intent') {
        const p3 = data.pipelines?.pipeline3 || {};
        if (document.getElementById('p3Topic')) document.getElementById('p3Topic').value = p3.topic || data.topic || '';
        if (document.getElementById('p3Domains')) document.getElementById('p3Domains').value = p3.domains || data.target_industries || '';
        if (document.getElementById('p3Locations')) document.getElementById('p3Locations').value = p3.locations || data.target_locations || '';
        if (document.getElementById('p3Titles')) document.getElementById('p3Titles').value = p3.titles || data.target_titles || '';
        if (document.getElementById('p3NumLeads')) document.getElementById('p3NumLeads').value = p3.num_leads || 50;
    }

    // Scroll smoothly to active pipeline container
    const activeForm = document.getElementById(`pipeline${pipelineType === 'verified' ? '1' : pipelineType === 'volume' ? '2' : '3'}Content`);
    if (activeForm) {
        activeForm.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
}

// Tab Switching
function switchPipelineTab(pipelineType) {
    // Update tab buttons
    document.querySelectorAll('.pipeline-selector-tab').forEach(tab => {
        tab.classList.remove('active');
        if (tab.dataset.pipeline === pipelineType) {
            tab.classList.add('active');
        }
    });
    
    // Update content sections
    document.querySelectorAll('.pipeline-content').forEach(content => {
        content.classList.remove('active');
    });
    document.getElementById(`pipeline${pipelineType === 'verified' ? '1' : pipelineType === 'volume' ? '2' : '3'}Content`).classList.add('active');
}

// Pipeline 1 Form Submission
function normalizeListInput(value) {
    return (value || '')
        .split(/[\n;,|]+/)
        .map(item => item.trim())
        .filter(Boolean)
        .join(', ');
}

(function() {
    const p1Form = document.getElementById('pipeline1Form');
    if (p1Form) {
        p1Form.addEventListener('submit', async (e) => {
            e.preventDefault();
            showLoading();
            
            try {
                const config = {
                    topic: document.getElementById('p1Topic').value,
                    domains: document.getElementById('p1Domains').value,
                    locations: document.getElementById('p1Locations').value,
                    titles: normalizeListInput(document.getElementById('p1Titles').value),
                    num_companies: parseInt(document.getElementById('p1NumCompanies').value)
                };
                
                const response = await apiRequest('/pipeline/verified', {
                    method: 'POST',
                    body: JSON.stringify(config)
                });
                
                currentJobId = response.job_id;
                currentJobContext = {
                    pipeline: 'pipeline1',
                    topic: config.topic,
                    domains: config.domains,
                    locations: config.locations,
                    titles: config.titles
                };
                showToast('Pipeline 1 Verified started! Check status below.', 'success');
                
                // Show status section and start polling
                showPipelineStatus(response.job_id, 'Pipeline 1 Verified');
                startStatusPolling(response.job_id);
                
            } catch (error) {
                showToast(error.message || 'Failed to start Pipeline 1', 'error');
            } finally {
                hideLoading();
            }
        });
    }
})();

// Pipeline 2 Form Submission
(function() {
    const p2Form = document.getElementById('pipeline2Form');
    if (p2Form) {
        p2Form.addEventListener('submit', async (e) => {
            e.preventDefault();
            showLoading();
            
            try {
                const config = {
                    topic: document.getElementById('p2Topic')?.value || '',
                    domains: document.getElementById('p2Domains').value,
                    locations: document.getElementById('p2Locations').value,
                    titles: document.getElementById('p2Titles').value,
                    num_leads: parseInt(document.getElementById('p2NumLeads').value),
                    verify_intent: document.getElementById('p2VerifyIntent')?.checked || false
                };
                
                // Add optional topic if provided
                const topic = document.getElementById('p2Topic').value.trim();
                if (topic) {
                    config.topic = topic;
                }
                if (config.verify_intent && !topic) {
                    throw new Error('Topic is required when intent verification is enabled');
                }
                
                const response = await apiRequest('/pipeline/volume', {
                    method: 'POST',
                    body: JSON.stringify(config)
                });
                
                currentJobId = response.job_id;
                currentJobContext = {
                    pipeline: 'pipeline2',
                    topic: topic,
                    domains: config.domains,
                    locations: config.locations,
                    titles: config.titles
                };
                showToast('Pipeline 2 Volume started! This may take 5-10 minutes.', 'success');
                
                showPipelineStatus(response.job_id, 'Pipeline 2 Volume');
                startStatusPolling(response.job_id);
                
            } catch (error) {
                showToast(error.message || 'Failed to start Pipeline 2', 'error');
            } finally {
                hideLoading();
            }
        });
    }
})();

// Pipeline 3 Form Submission
(function() {
    const p3Form = document.getElementById('pipeline3Form');
    if (p3Form) {
        p3Form.addEventListener('submit', async (e) => {
            e.preventDefault();
            showLoading();
            
            try {
                const config = {
                    topic: document.getElementById('p3Topic').value,
                    domains: document.getElementById('p3Domains').value,
                    locations: document.getElementById('p3Locations').value,
                    titles: document.getElementById('p3Titles').value
                };
                
                // Add optional num_leads if provided
                const numLeads = document.getElementById('p3NumLeads').value;
                if (numLeads) {
                    config.num_leads = parseInt(numLeads);
                }
                
                const response = await apiRequest('/pipeline/intent', {
                    method: 'POST',
                    body: JSON.stringify(config)
                });
                
                currentJobId = response.job_id;
                currentJobContext = {
                    pipeline: 'pipeline3',
                    topic: config.topic,
                    domains: config.domains,
                    locations: config.locations,
                    titles: config.titles
                };
                showToast('Pipeline 3 Intent started! This may take 10-15 minutes.', 'success');
                
                showPipelineStatus(response.job_id, 'Pipeline 3 Intent');
                startStatusPolling(response.job_id);
                
            } catch (error) {
                if (error.message.includes('BETA tier')) {
                    showToast('Pipeline 3 requires BETA subscription. Please upgrade.', 'warning');
                } else {
                    showToast(error.message || 'Failed to start Pipeline 3', 'error');
                }
            } finally {
                hideLoading();
            }
        });
    }
})();

// Show Pipeline Status Section
function showPipelineStatus(jobId, pipelineName) {
    const statusSection = document.getElementById('pipelineStatusSection');
    statusSection.style.display = 'block';
    resetPipelineResultsDisplay();
    
    document.getElementById('statusJobId').textContent = `Job ID: ${jobId}`;
    document.getElementById('statusMessage').textContent = 'Initializing pipeline...';
    document.getElementById('statusBadge').className = 'status-badge running';
    document.getElementById('statusBadge').textContent = 'Running';
    document.getElementById('progressBar').style.width = '0%';
    
    // Scroll to status section
    statusSection.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function resetPipelineResultsDisplay() {
    const resultsSection = document.getElementById('pipelineResultsSection');
    if (resultsSection) resultsSection.style.display = 'none';

    const statDefaults = {
        resultsTotalLeads: '0',
        resultsWithEmail: '0',
        resultsAvgScore: '0',
        resultsHotHigh: '0'
    };
    Object.entries(statDefaults).forEach(([id, value]) => {
        const el = document.getElementById(id);
        if (el) el.textContent = value;
    });

    const tbody = document.getElementById('resultsTableBody');
    if (tbody) {
        tbody.innerHTML = '<tr><td colspan="7" style="text-align: center; padding: 20px;">Waiting for the new run to finish</td></tr>';
    }
}

// Start Status Polling
function startStatusPolling(jobId = currentJobId) {
    if (statusPollInterval) {
        clearInterval(statusPollInterval);
    }
    
    const polledJobId = jobId;
    statusPollInterval = setInterval(async () => {
        try {
            if (currentJobId !== polledJobId) {
                clearInterval(statusPollInterval);
                return;
            }

            const status = await apiRequest(`/pipeline/status/${polledJobId}`);
            updatePipelineStatus(status);
            
            // Stop polling if completed or failed
            if (status.status === 'completed' || status.status === 'failed') {
                clearInterval(statusPollInterval);
                
                if (status.status === 'completed') {
                    // Load and display results
                    loadPipelineResults(polledJobId);
                }
            }
        } catch (error) {
            console.error('Status polling error:', error);
        }
    }, 3000); // Poll every 3 seconds
}

// Update Pipeline Status Display
function updatePipelineStatus(status) {
    const statusBadge = document.getElementById('statusBadge');
    const statusMessage = document.getElementById('statusMessage');
    const progressBar = document.getElementById('progressBar');
    
    // Update badge
    statusBadge.className = `status-badge ${status.status}`;
    statusBadge.textContent = status.status.charAt(0).toUpperCase() + status.status.slice(1);
    
    // Update message
    statusMessage.textContent = status.progress_message || `Status: ${status.status}`;
    
    // Update progress bar
    progressBar.style.width = `${status.progress || 0}%`;
    
    // Show error if failed
    if (status.status === 'failed' && status.error) {
        statusMessage.textContent = status.error;
        showToast(status.error, 'error');
        console.error('Pipeline error:', status.error);
    }
}

// Load and Display Pipeline Results
async function loadPipelineResults(jobId) {
    try {
        showLoading();
        
        const response = await apiRequest(`/pipeline/results/${jobId}`);
        
        if (response.status !== 'completed') {
            showToast('Results not ready yet.', 'info');
            return;
        }
        
        const results = response.results;
        currentJobId = jobId; // Save for CSV download
        
        // Detect pipeline type and unified intelligence payload
        const pipelineType = results.pipeline || '';
        const intelligence = results.revenue_intelligence || {};
        const intelligenceSummary = intelligence.summary || {};
        
        // Show results section
        document.getElementById('pipelineResultsSection').style.display = 'block';
        syncAutopilotOptions();
        
        // Unified revenue score is available for every pipeline
        const avgScoreStat = document.getElementById('avgScoreStat');
        const scoreColumns = document.querySelectorAll('.score-column');
        if (avgScoreStat) avgScoreStat.style.display = '';
        scoreColumns.forEach(el => el.style.display = '');
        
        // Update summary stats
        const leads = results.leads || [];
        const withEmail = leads.filter(l => l.email && l.email !== 'N/A').length;
        const scores = leads.map(l => l.revenue_score || l.confidence_score || l.intent_score || 0).filter(s => s > 0);
        const avgRaw = scores.length > 0 ? scores.reduce((a,b) => a+b, 0) / scores.length : 0;
        // Display avg as percentage if 0-1 scale
        const avgScore = intelligenceSummary.average_revenue_score || (avgRaw > 0 && avgRaw <= 1 ? (avgRaw * 100).toFixed(0) : avgRaw.toFixed(1));
        const tierBreakdown = intelligenceSummary.tier_breakdown || {};
        const hotHighCount = intelligenceSummary.hot_or_high ?? ((tierBreakdown.hot || 0) + (tierBreakdown.high || 0));
        
        document.getElementById('resultsTotalLeads').textContent = leads.length;
        document.getElementById('resultsWithEmail').textContent = withEmail;
        document.getElementById('resultsAvgScore').textContent = avgScore;
        document.getElementById('resultsHotHigh').textContent = hotHighCount;
        
        // Calculate MX Deliverable leads
        const deliverableCount = leads.filter(l => {
            const dt = String(l.deliverability_tier || '').toLowerCase();
            return dt.includes('platinum') || dt.includes('gold') || (l.email && l.email !== 'N/A');
        }).length;
        const delivCountEl = document.getElementById('resultsDeliverableCount');
        if (delivCountEl) delivCountEl.textContent = deliverableCount;

        renderAgenticAuditPanel(results.agentic_audit || {}, leads);
        renderRevenueIntelligencePanel(intelligence, leads, pipelineType);
        renderCompanyIntelligencePanel(results.company_intelligence || {}, leads);
        
        // Save to window for real-time instant search & role filtering
        window.currentPipelineLeads = leads;
        window.currentReviewSignalsCount = results.review_signals_count || (results.review_signals || []).length || 0;
        
        renderLeadsRows(leads);
        
        // Auto-refresh Dashboard stats in background
        if (typeof loadDashboardStats === 'function') {
            loadDashboardStats();
        }
        
        // Scroll to results
        document.getElementById('pipelineResultsSection').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        
        const reviewSignals = results.review_signals_count || (results.review_signals || []).length || 0;
        showToast(
            leads.length > 0
                ? `Results loaded: ${leads.length} leads found!`
                : reviewSignals > 0
                    ? `${reviewSignals} LinkedIn signals found; Apollo did not return contact-ready leads yet.`
                    : 'Results loaded: no leads found.',
            leads.length > 0 ? 'success' : 'warning'
        );
        
    } catch (error) {
        showToast('Failed to load results: ' + error.message, 'error');
    } finally {
        hideLoading();
    }
}


// Render Lead Rows with Enterprise Deliverability Shield, Committee Badges, Pitch Angles, and Temperature
function renderLeadsRows(leadsToRender) {
    window.currentRenderedLeads = leadsToRender;
    const tbody = document.getElementById('resultsTableBody');
    if (!tbody) return;
    tbody.innerHTML = '';
    
    if (!leadsToRender || leadsToRender.length === 0) {
        const reviewSignals = window.currentReviewSignalsCount || 0;
        const emptyMessage = reviewSignals > 0
            ? `${reviewSignals} LinkedIn signal${reviewSignals === 1 ? '' : 's'} found, but none matched filter criteria.`
            : 'No matching leads found.';
        tbody.innerHTML = `
            <tr>
                <td colspan="7" style="text-align: center; padding: 24px; color: var(--text-muted);">
                    <strong><i class="fas fa-search"></i> ${escapeHtml(emptyMessage)}</strong>
                </td>
            </tr>
        `;
        return;
    }
    
    leadsToRender.forEach((lead, index) => {
        const row = document.createElement('tr');
        const rawScore = lead.revenue_score || lead.confidence_score || lead.intent_score || 0;
        const displayScore = rawScore > 0 && rawScore <= 1 ? (rawScore * 100).toFixed(0) : rawScore.toFixed(1);
        const tier = lead.revenue_tier || 'low';
        const leadStatus = lead.lead_status || lead.status || lead.lead_quality || '';
        const statusLabel = leadStatus ? formatActionLabel(leadStatus) : '';
        const action = lead.recommended_action || lead.next_best_action || leadStatus || 'review_lead';
        
        // Deliverability Shield Badge
        const delivTier = String(lead.deliverability_tier || '').toLowerCase();
        let delivBadge = '';
        if (delivTier.includes('platinum')) {
            delivBadge = '<div class="deliverability-badge deliverability-platinum" title="Verified Corporate MX Domain"><i class="fas fa-shield-alt"></i> Platinum MX</div>';
        } else if (delivTier.includes('gold')) {
            delivBadge = '<div class="deliverability-badge deliverability-gold" title="Corporate Domain Inferred"><i class="fas fa-shield-alt"></i> Gold</div>';
        } else if (delivTier.includes('silver')) {
            delivBadge = '<div class="deliverability-badge deliverability-silver" title="Public Inbox Provider"><i class="fas fa-inbox"></i> Public Inbox</div>';
        } else if (delivTier.includes('risk')) {
            delivBadge = '<div class="deliverability-badge deliverability-risk" title="Deliverability Risk"><i class="fas fa-exclamation-triangle"></i> Risk</div>';
        }

        const emailHtml = lead.email && lead.email !== 'N/A'
            ? `<div style="font-weight:600;">${escapeHtml(lead.email)}</div>${delivBadge}`
            : leadStatus === 'INTENT_LINKEDIN_READY'
                ? '<span class="tier-mini tier-medium">LinkedIn only</span>'
                : leadStatus === 'ACCOUNT_INTENT_ALT_CONTACT'
                    ? '<span class="tier-mini tier-medium">Account intent</span>'
                    : '<span style="color:var(--text-muted);">N/A</span>';
                    
        const profile = lead.company_profile || lead.company_intelligence || {};
        const classifications = profile.classifications || [];
        const topClassification = classifications[0]?.label || classifications[0]?.classification || '';
        const companyMeta = [
            lead.company_domain || profile.primary_domain,
            profile.business_model,
            topClassification
        ].filter(Boolean);
        
        // ABM Penetration Multi-Threading Badge
        const penetration = String(lead.account_penetration_status || '').toLowerCase();
        const penetrationHtml = penetration.includes('multithreaded')
            ? '<div class="account-penetration-badge" title="Multi-threaded ABM Account"><i class="fas fa-sitemap"></i> ABM Multi-Threaded</div>'
            : '';

        const signalNote = lead.intent_attribution === 'account_intent' && lead.original_signal_person
            ? `Signal: ${lead.original_signal_person}`
            : statusLabel;
            
        // Buying Committee Roles (Economic, Operational, Technical, Initiator)
        const committeeRole = lead.buying_committee_role || '';
        let committeeBadge = '';
        if (committeeRole === 'economic_buyer') {
            committeeBadge = '<span class="committee-badge committee-economic"><i class="fas fa-crown"></i> Economic Buyer</span>';
        } else if (committeeRole === 'operational_evaluator') {
            committeeBadge = '<span class="committee-badge committee-operational"><i class="fas fa-cogs"></i> Operational Lead</span>';
        } else if (committeeRole === 'technical_evaluator') {
            committeeBadge = '<span class="committee-badge committee-technical"><i class="fas fa-code"></i> Technical Evaluator</span>';
        } else if (committeeRole === 'initiator') {
            committeeBadge = '<span class="committee-badge committee-initiator"><i class="fas fa-user-tag"></i> Initiator</span>';
        }
        
        // Persona Pitch Angle Chip - format cleanly, never display raw snake_case or debug slugs
        const pitchAngleRaw = lead.persona_pitch_angle || lead.committee_pitch_angle || '';
        let pitchAngleText = pitchAngleRaw;
        let isVerifiedBadge = false;

        if (pitchAngleRaw.toLowerCase().includes('verified_signal') || pitchAngleRaw.toLowerCase().includes('verified_executive')) {
            pitchAngleText = 'Verified Executive';
            isVerifiedBadge = true;
        } else if (pitchAngleRaw.includes('_')) {
            pitchAngleText = pitchAngleRaw.split('_').map(w => w.charAt(0).toUpperCase() + w.slice(1)).join(' ');
        }

        const pitchAngleHtml = pitchAngleText
            ? `<div class="pitch-angle-chip ${isVerifiedBadge ? 'verified-badge' : ''}" title="${isVerifiedBadge ? 'Verified C-Level / VP Decision Maker' : escapeAttr(pitchAngleText)}"><i class="fas ${isVerifiedBadge ? 'fa-shield-alt' : 'fa-bullseye'}"></i> ${escapeHtml(pitchAngleText.length > 55 ? pitchAngleText.substring(0, 55) + '...' : pitchAngleText)}</div>`
            : '';

        const committeeContextHtml = lead.committee_context
            ? `<div style="margin-top:4px;color:#818cf8;font-size:11px;" title="${escapeAttr(lead.committee_context)}"><i class="fas fa-users"></i> ${escapeHtml(lead.committee_context.length > 70 ? lead.committee_context.substring(0, 70) + '...' : lead.committee_context)}</div>`
            : '';

        row.innerHTML = `
            <td>${escapeHtml(lead.name || 'N/A')}</td>
            <td>
                <div style="font-weight:600;">${escapeHtml(lead.title || 'N/A')}</div>
                ${committeeBadge}
                ${pitchAngleHtml}
            </td>
            <td>
                <strong>${escapeHtml(lead.company || lead.company_name || profile.name || 'N/A')}</strong>
                ${companyMeta.length ? `<div class="company-cell-detail">${companyMeta.map(item => `<span>${escapeHtml(String(item))}</span>`).join('')}</div>` : ''}
                ${penetrationHtml}
            </td>
            <td>${emailHtml}</td>
            <td>
                ${safeExternalUrl(lead.linkedin_url) 
                    ? `<a href="${escapeAttr(safeExternalUrl(lead.linkedin_url))}" target="_blank" rel="noopener noreferrer" class="btn btn-secondary btn-sm" style="padding:4px 8px;"><i class="fab fa-linkedin"></i> View</a>` 
                    : '<span style="color:var(--text-muted);">N/A</span>'}
            </td>
            <td class="score-column">
                <div style="display:flex; flex-direction:column; gap:4px; align-items:center;">
                    <span class="score-badge ${getScoreClass(rawScore)}">${displayScore}</span>
                    ${(() => {
                        const temp = String(lead.lead_temperature || (rawScore >= 70 ? 'hot' : (rawScore >= 45 ? 'warm' : 'cold'))).toLowerCase();
                        if (temp === 'hot' || temp === 'high' || rawScore >= 70) {
                            return '<span class="temp-badge temp-hot"><i class="fas fa-fire"></i> Hot</span>';
                        } else if (temp === 'warm' || temp === 'medium' || rawScore >= 45) {
                            return '<span class="temp-badge temp-warm"><i class="fas fa-sun"></i> Warm</span>';
                        } else {
                            return '<span class="temp-badge temp-cold"><i class="fas fa-snowflake"></i> Cold</span>';
                        }
                    })()}
                </div>
            </td>
            <td>
                <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                    <span style="font-weight:600;">${escapeHtml(action)}</span>
                    ${(() => {
                        const readiness = lead.outreach_readiness || lead.deal_brief?.outreach_readiness || '';
                        if (readiness === 'READY_TO_ENGAGE') return '<span style="font-size:10px;padding:2px 6px;border-radius:4px;background:rgba(16,185,129,0.2);color:#34d399;font-weight:700;">READY</span>';
                        if (readiness === 'REVIEW_REQUIRED') return '<span style="font-size:10px;padding:2px 6px;border-radius:4px;background:rgba(245,158,11,0.2);color:#fbbf24;font-weight:700;">REVIEW</span>';
                        return '';
                    })()}
                </div>
                ${lead.deal_brief?.why_now_trigger ? `<div style="margin-top:4px;color:#34d399;font-size:11px;" title="${escapeAttr(lead.deal_brief.recommended_pitch_hook || '')}"><i class="fas fa-bullseye"></i> ${escapeHtml(String(lead.deal_brief.why_now_trigger).substring(0, 85))}</div>` : ''}
                ${signalNote ? `<div style="margin-top:4px;color:var(--text-muted);font-size:12px;">${escapeHtml(signalNote)}</div>` : ''}
                ${committeeContextHtml}
                ${lead.email && lead.email !== 'N/A' 
                    ? `<button type="button" class="btn-cadence" onclick="openLeadOutreachModal(${index})" title="Generate role-based draft and start 24-48h automated cadence"><i class="fas fa-paper-plane"></i> Outreach & Cadence</button>` 
                    : ''}
            </td>
        `;
        tbody.appendChild(row);
    });
}

// Instant Real-Time Client-Side Table Filter & Search
function filterLeadResultsTable() {
    const allLeads = window.currentPipelineLeads || [];
    if (!allLeads.length) return;
    
    const search = (document.getElementById('leadTableSearch')?.value || '').toLowerCase().trim();
    const roleFilter = document.getElementById('leadTableRoleFilter')?.value || 'all';
    const delivFilter = document.getElementById('leadTableDeliverabilityFilter')?.value || 'all';
    const tempFilter = document.getElementById('leadTableTempFilter')?.value || 'all';

    const filtered = allLeads.filter(lead => {
        const rawScore = lead.revenue_score || lead.confidence_score || lead.intent_score || 0;
        if (search) {
            const text = `${lead.name || ''} ${lead.title || ''} ${lead.company || ''} ${lead.email || ''}`.toLowerCase();
            if (!text.includes(search)) return false;
        }
        if (roleFilter !== 'all') {
            const role = String(lead.buying_committee_role || '').toLowerCase();
            if (role !== roleFilter) return false;
        }
        if (delivFilter !== 'all') {
            const tier = String(lead.deliverability_tier || '').toLowerCase();
            if (!tier.includes(delivFilter)) return false;
        }
        if (tempFilter !== 'all') {
            const leadTemp = String(lead.lead_temperature || (rawScore >= 70 ? 'hot' : (rawScore >= 45 ? 'warm' : 'cold'))).toLowerCase();
            if (tempFilter === 'hot' && !['hot', 'high'].includes(leadTemp) && rawScore < 70) return false;
            if (tempFilter === 'warm' && !['warm', 'medium'].includes(leadTemp) && (rawScore < 45 || rawScore >= 70)) return false;
            if (tempFilter === 'cold' && !['cold', 'low'].includes(leadTemp) && rawScore >= 45) return false;
        }
        return true;
    });

    renderLeadsRows(filtered);
}

function resetLeadTableFilters() {
    const searchInput = document.getElementById('leadTableSearch');
    const roleSelect = document.getElementById('leadTableRoleFilter');
    const delivSelect = document.getElementById('leadTableDeliverabilityFilter');
    const tempSelect = document.getElementById('leadTableTempFilter');
    if (searchInput) searchInput.value = '';
    if (roleSelect) roleSelect.value = 'all';
    if (delivSelect) delivSelect.value = 'all';
    if (tempSelect) tempSelect.value = 'all';
    renderLeadsRows(window.currentPipelineLeads || []);
}

// ── Interactive Lead Outreach & Cadence Modal ──────────────────────────────
let currentOutreachLead = null;

async function openLeadOutreachModal(leadIndex) {
    const leads = window.currentRenderedLeads || window.currentPipelineLeads || [];
    const lead = leads[leadIndex];
    if (!lead) return;
    currentOutreachLead = lead;
    
    document.getElementById('modalLeadName').textContent = lead.name || 'Prospect';
    document.getElementById('modalLeadMeta').textContent = `${lead.title || 'Decision Maker'} @ ${lead.company || 'Company'}`;
    
    const rawScore = lead.revenue_score || lead.confidence_score || lead.intent_score || 0;
    const temp = String(lead.lead_temperature || (rawScore >= 70 ? 'hot' : (rawScore >= 45 ? 'warm' : 'cold'))).toLowerCase();
    const tempEl = document.getElementById('modalLeadTemp');
    if (tempEl) {
        const isHot = temp === 'hot' || temp === 'high' || rawScore >= 70;
        const isWarm = temp === 'warm' || temp === 'medium' || (rawScore >= 45 && rawScore < 70);
        tempEl.className = `temp-badge temp-${isHot ? 'hot' : (isWarm ? 'warm' : 'cold')}`;
        tempEl.innerHTML = isHot ? '<i class="fas fa-fire"></i> Hot' : (isWarm ? '<i class="fas fa-sun"></i> Warm' : '<i class="fas fa-snowflake"></i> Cold');
    }
    
    const role = lead.buying_committee_role || 'operational_evaluator';
    const roleEl = document.getElementById('modalLeadRole');
    if (roleEl) {
        if (role === 'economic_buyer') {
            roleEl.className = 'committee-badge committee-economic';
            roleEl.innerHTML = '<i class="fas fa-crown"></i> Economic Buyer';
        } else if (role === 'technical_evaluator') {
            roleEl.className = 'committee-badge committee-technical';
            roleEl.innerHTML = '<i class="fas fa-code"></i> Technical Evaluator';
        } else {
            roleEl.className = 'committee-badge committee-operational';
            roleEl.innerHTML = '<i class="fas fa-cogs"></i> Operational Lead';
        }
    }
    
    document.getElementById('modalPitchType').value = 'auto';
    document.getElementById('modalEmailSubject').value = 'Generating personalized outreach draft...';
    document.getElementById('modalEmailBody').value = 'Composing role-aligned outreach for ' + (lead.name || 'prospect') + '...';
    document.getElementById('leadOutreachModal').style.display = 'flex';
    
    await fetchCadenceDraft('auto');
}

async function changeOutreachPitchType() {
    const pitchType = document.getElementById('modalPitchType')?.value || 'auto';
    await fetchCadenceDraft(pitchType);
}

async function fetchCadenceDraft(pitchType) {
    if (!currentOutreachLead) return;
    try {
        const currentModel = window.currentEngagementModel || (document.getElementById('hybridEngagementModel')?.value) || 'custom_engineering';
        const response = await apiRequest('/cadence/draft-single', {
            method: 'POST',
            body: JSON.stringify({
                lead: currentOutreachLead,
                pitch_type: pitchType,
                engagement_model: currentModel
            })
        });
        if (response?.draft) {
            document.getElementById('modalEmailSubject').value = response.draft.subject || '';
            document.getElementById('modalEmailBody').value = response.draft.body || '';
        }
    } catch (err) {
        console.error('Draft generation error:', err);
        showToast('Draft generation: ' + err.message, 'warning');
    }
}

function closeLeadOutreachModal() {
    document.getElementById('leadOutreachModal').style.display = 'none';
    currentOutreachLead = null;
}

async function sendLeadCadenceNow() {
    if (!currentOutreachLead) return;
    const subject = document.getElementById('modalEmailSubject')?.value?.trim();
    const body = document.getElementById('modalEmailBody')?.value?.trim();
    const enableFollowup = document.getElementById('modalEnableFollowup')?.checked;
    const enableVoice = document.getElementById('modalEnableVoice')?.checked;
    
    if (!subject || !body) {
        showToast('Please provide a subject and body before sending.', 'warning');
        return;
    }
    
    const sendBtn = document.getElementById('btnSendLeadCadence');
    if (sendBtn) {
        sendBtn.disabled = true;
        sendBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Dispatching...';
    }
    
    try {
        const response = await apiRequest('/cadence/send-and-enroll', {
            method: 'POST',
            body: JSON.stringify({
                lead: currentOutreachLead,
                subject: subject,
                body: body,
                enable_followup: enableFollowup,
                enable_voice: enableVoice,
                followup_delay_hours: 36
            })
        });
        
        const sendDetails = response?.send_details || {};
        if (sendDetails.simulated) {
            showToast(`Cadence enrolled for ${currentOutreachLead.email} (Simulated — connect Gmail/SMTP/SendGrid in Settings for live sending).`, 'warning');
        } else {
            showToast(`Live email sent to ${currentOutreachLead.email}! Enrolled in automated follow-up cadence.`, 'success');
        }
        closeLeadOutreachModal();
    } catch (err) {
        showToast('Failed to send outreach: ' + err.message, 'error');
    } finally {
        if (sendBtn) {
            sendBtn.disabled = false;
            sendBtn.innerHTML = '<i class="fas fa-rocket"></i> Send & Launch Cadence';
        }
    }
}

async function triggerCadenceCheckNow() {
    const btn = document.getElementById('btnRunCadenceCheck');
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Checking Cadences...';
    }
    try {
        const res = await apiRequest('/cadence/process-followups', { method: 'POST' });
        showToast(`Cadence Check: ${res.followups_sent || 0} follow-up emails sent, ${res.voice_calls_queued || 0} voice calls queued!`, 'success');
    } catch (err) {
        showToast('Cadence check error: ' + err.message, 'error');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = '<i class="fas fa-sync-alt"></i> Run 24-48h Cadence Check';
        }
    }
}


function renderRevenueIntelligencePanel(intelligence, leads, pipelineType) {
    const panel = document.getElementById('revenueIntelligencePanel');
    if (!panel) return;

    const summary = intelligence?.summary || {};
    if (!summary.total_leads && !leads.length) {
        panel.style.display = 'none';
        return;
    }

    panel.style.display = 'block';
    document.getElementById('riPipelineBadge').textContent = (pipelineType || 'pipeline').replace(/_/g, ' ');

    const actionBreakdown = summary.next_best_action_breakdown || {};
    const actionEntries = Object.entries(actionBreakdown);
    document.getElementById('riActionBreakdown').innerHTML = actionEntries.length
        ? actionEntries.map(([action, count]) => `
            <div class="ri-breakdown-item">
                <span>${escapeHtml(formatActionLabel(action))}</span>
                <strong>${count}</strong>
            </div>
        `).join('')
        : '<div class="ri-breakdown-item"><span>No action data yet</span><strong>0</strong></div>';

    const topLeads = summary.top_leads || leads
        .slice()
        .sort((a, b) => (b.revenue_score || 0) - (a.revenue_score || 0))
        .slice(0, 3);

    document.getElementById('riTopLeads').innerHTML = topLeads.length
        ? topLeads.map(lead => `
            <div class="ri-top-lead">
                <strong>${escapeHtml(lead.name || 'Unknown')}</strong>
                <span>${escapeHtml(lead.company || lead.company_name || 'N/A')}</span>
                <span class="score-badge ${getScoreClass(lead.revenue_score || 0)}">${lead.revenue_score || 0}</span>
            </div>
        `).join('')
        : '';
}

function renderCompanyIntelligencePanel(companyIntelligence, leads) {
    const panel = document.getElementById('companyIntelligencePanel');
    const grid = document.getElementById('companyProfilesGrid');
    const countBadge = document.getElementById('companyProfileCount');
    if (!panel || !grid || !countBadge) return;

    const profilesById = new Map();
    (leads || []).forEach(lead => {
        const profile = lead.company_profile || lead.company_intelligence;
        if (!profile || !profile.id) return;
        if (!profilesById.has(profile.id)) {
            profilesById.set(profile.id, profile);
        }
    });

    const profiles = Array.from(profilesById.values())
        .sort((a, b) => (b.confidence || 0) - (a.confidence || 0))
        .slice(0, 6);

    if (!profiles.length) {
        panel.style.display = 'none';
        return;
    }

    panel.style.display = 'block';
    const total = companyIntelligence.companies_profiled || profilesById.size;
    countBadge.textContent = `${total} profile${total === 1 ? '' : 's'}`;
    grid.innerHTML = profiles.map(profile => renderCompanyProfileCard(profile)).join('');
}

function renderCompanyProfileCard(profile) {
    const classifications = (profile.classifications || []).slice(0, 4);
    const signals = (profile.signals || []).slice(0, 2);
    const technologies = (profile.technologies || []).slice(0, 4);
    const domain = profile.primary_domain || '';
    const confidence = profile.confidence ? `${Math.round(Number(profile.confidence) * 100)}%` : '';
    const meta = [
        profile.industry,
        profile.business_model,
        confidence ? `Confidence ${confidence}` : ''
    ].filter(Boolean);

    return `
        <div class="company-profile-card">
            <h4>${escapeHtml(profile.name || 'Unknown Company')}</h4>
            <small>${domain ? escapeHtml(domain) : 'Domain pending'}</small>
            ${meta.length ? `<div class="company-profile-meta">${meta.map(item => `<span class="company-chip">${escapeHtml(item)}</span>`).join('')}</div>` : ''}
            ${classifications.length ? `<div class="company-profile-meta">${classifications.map(item => {
                const label = item.label || item.classification || '';
                const score = item.score != null ? ` ${Math.round(Number(item.score) * 100)}%` : '';
                return `<span class="company-chip">${escapeHtml(label + score)}</span>`;
            }).join('')}</div>` : ''}
            ${technologies.length ? `<div class="company-profile-meta">${technologies.map(item => `<span class="company-chip">${escapeHtml(String(item))}</span>`).join('')}</div>` : ''}
            ${signals.length ? signals.map(signal => `
                <div class="company-profile-signal">
                    <strong>${escapeHtml(formatActionLabel(signal.type || 'signal'))}:</strong>
                    ${escapeHtml(signal.description || '')}
                </div>
            `).join('') : ''}
        </div>
    `;
}

function formatActionLabel(action) {
    return String(action || '')
        .replace(/_/g, ' ')
        .replace(/\b\w/g, char => char.toUpperCase());
}

// Get Score Class for Badge Color
// Supports both 0-1 scale (Pipeline 1) and 0-100 scale (Pipeline 3)
function getScoreClass(score) {
    // Normalize: if score is 0-1 range, convert to 0-100
    const s = score <= 1 ? score * 100 : score;
    if (s >= 75) return 'score-hot';
    if (s >= 60) return 'score-high';
    if (s >= 45) return 'score-medium';
    return 'score-low';
}

// Download Results as CSV
async function downloadResultsCSV() {
    if (!currentJobId) {
        showToast('No results to download', 'warning');
        return;
    }
    
    try {
        showLoading();
        
        const response = await fetch(`${API_BASE_URL}/pipeline/results/${currentJobId}/download/csv`, {
            method: 'GET',
            headers: {
                'Authorization': `Bearer ${authToken}`
            }
        });
        
        if (!response.ok) {
            throw new Error('Failed to download CSV');
        }
        
        const savedPath = response.headers.get('X-CSV-Path');
        const blob = await response.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `${currentJobId}_leads.csv`;
        document.body.appendChild(a);
        a.click();
        window.URL.revokeObjectURL(url);
        document.body.removeChild(a);
        
        showToast(savedPath ? `CSV downloaded and saved to ${savedPath}` : 'CSV downloaded successfully!', 'success');
        
    } catch (error) {
        showToast('Failed to download CSV: ' + error.message, 'error');
    } finally {
        hideLoading();
    }
}

// View Results Modal (Optional - can expand later)
function viewResultsModal() {
    showToast('Detailed view coming soon! Use table for now.', 'info');
}

// Generate Email Drafts from Pipeline Results
async function generateEmailDrafts() {
    if (!currentJobId) {
        showToast('No pipeline results to generate drafts from.', 'warning');
        return;
    }

    const btn = document.getElementById('generateDraftsBtn');
    const origText = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Generating Drafts...';

    try {
        showLoading();

        const icpTopic = getCurrentIcpTopic();

        const response = await apiRequest('/email-drafts/generate', {
            method: 'POST',
            body: JSON.stringify({
                job_id: currentJobId,
                icp_topic: icpTopic
            })
        });

        const drafted = response.drafted || 0;
        const skipped = response.skipped_no_email || 0;
        const invalid = response.invalid_email || 0;

        showToast(
            `Generated ${drafted} email drafts! (${skipped} skipped, ${invalid} invalid)`,
            drafted > 0 ? 'success' : 'warning'
        );

        // Navigate to Email Drafts page to review
        if (drafted > 0) {
            const fileId = response.drafts_file
                ? response.drafts_file.split(/[\\/]/).pop().replace(/\.json$/, '')
                : currentJobId;
            openDraftBatch(fileId);
        }

    } catch (error) {
        showToast('Failed to generate drafts: ' + error.message, 'error');
    } finally {
        hideLoading();
        btn.disabled = false;
        btn.innerHTML = origText;
    }
}

// ==================== AUTONOMOUS WORKFLOW ====================

function getCurrentIcpTopic() {
    if (currentJobContext?.topic) {
        return currentJobContext.topic;
    }

    const topicIds = ['p3Topic', 'p1Topic', 'p2Topic'];
    for (const id of topicIds) {
        const el = document.getElementById(id);
        if (el && el.value && el.value.trim()) return el.value.trim();
    }
    return '';
}

function syncAutopilotOptions() {
    const requireApproval = document.getElementById('autopilotRequireApproval');
    const autoSend = document.getElementById('autopilotAutoSend');
    const summary = document.getElementById('autopilotLaunchSummary');
    if (!requireApproval || !autoSend || !summary) return;

    if (requireApproval.checked) {
        autoSend.checked = false;
        autoSend.disabled = true;
    } else {
        autoSend.disabled = false;
    }

    const voiceEnabled = document.getElementById('autopilotVoiceEnabled')?.checked;
    const emailMode = requireApproval.checked ? 'held for review' : autoSend.checked ? 'auto-sent after drafting' : 'prepared for manual send';
    const voiceMode = voiceEnabled ? 'voice queue enabled for warm leads only' : 'voice disabled';
    summary.textContent = `Drafts will be ${emailMode}; engagement, replies, meetings, CRM, and learning will be tracked. ${voiceMode}.`;
}

async function launchAutonomousWorkflow() {
    if (!currentJobId) {
        showToast('Run a pipeline and load results before launching Autopilot.', 'warning');
        return;
    }

    const btn = document.getElementById('launchAutopilotBtn');
    const origText = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Launching...';

    try {
        showLoading();
        const requireApproval = document.getElementById('autopilotRequireApproval')?.checked !== false;
        const autoSend = document.getElementById('autopilotAutoSend')?.checked === true && !requireApproval;
        const enableVoice = document.getElementById('autopilotVoiceEnabled')?.checked === true;
        const publicBase = API_BASE_URL.replace(/\/api$/, '');

        const response = await apiRequest('/autonomous-workflows/start', {
            method: 'POST',
            body: JSON.stringify({
                job_id: currentJobId,
                icp_topic: getCurrentIcpTopic(),
                generate_email: true,
                require_approval: requireApproval,
                auto_send_email: autoSend,
                enable_voice_assistant: enableVoice,
                voice_provider: 'twilio_openai_realtime',
                voice_min_revenue_score: 72,
                public_base_url: publicBase
            })
        });

        currentAutonomousWorkflow = response.workflow;
        showToast('Autopilot workflow created.', 'success');
        showPage('autonomous');
    } catch (error) {
        showToast('Failed to launch Autopilot: ' + error.message, 'error');
    } finally {
        hideLoading();
        btn.disabled = false;
        btn.innerHTML = origText;
    }
}

async function loadAutonomousWorkflows() {
    const container = document.getElementById('autonomousWorkflowList');
    if (!container) return;

    try {
        const response = await apiRequest('/autonomous-workflows');
        const workflows = response.workflows || [];
        renderAutonomousWorkflows(workflows);
    } catch (error) {
        container.innerHTML = `<p style="text-align:center; color:var(--text-muted); padding:40px 0;">Failed to load Autopilot workflows.</p>`;
        showToast('Failed to load Autopilot workflows: ' + error.message, 'error');
    }
}

function renderAutonomousWorkflows(workflows) {
    const container = document.getElementById('autonomousWorkflowList');
    if (!container) return;

    if (!workflows.length) {
        container.innerHTML = '<p style="text-align:center; color:var(--text-muted); padding:40px 0;">Launch Autopilot from a completed pipeline result to create a workflow.</p>';
        return;
    }

    container.innerHTML = workflows.map(renderAutonomousWorkflowCard).join('');
}

function renderAutonomousWorkflowCard(workflow) {
    const summary = workflow.summary || {};
    const engagement = summary.engagement || {};
    const stages = workflow.stages || [];
    const leads = workflow.leads || [];
    const voiceBreakdown = summary.voice_status_breakdown || {};
    const voiceEnabled = workflow.voice_enabled || workflow.config?.enable_voice_assistant;
    const created = workflow.created_at ? new Date(workflow.created_at).toLocaleString() : '';
    const leadOptions = leads.slice(0, 25).map(lead =>
        `<option value="${escapeAttr(lead.lead_key || '')}">${escapeHtml(lead.name || 'Unknown')} - ${escapeHtml(lead.company || 'N/A')}</option>`
    ).join('');

    return `
        <div class="autonomous-workflow-card">
            <div class="workflow-card-header">
                <div>
                    <h3>${escapeHtml(workflow.id)}</h3>
                    <p>${escapeHtml(workflow.config?.pipeline_type || workflow.job_id || '')} · ${escapeHtml(created)}</p>
                </div>
                <span class="workflow-status-badge status-${escapeAttr(workflow.status || 'ready')}">${escapeHtml(formatActionLabel(workflow.status || 'ready'))}</span>
            </div>

            <div class="workflow-summary-grid">
                <div><strong>${summary.total_leads || 0}</strong><span>Leads</span></div>
                <div><strong>${summary.with_email || 0}</strong><span>With Email</span></div>
                <div><strong>${summary.average_revenue_score || 0}</strong><span>Avg Score</span></div>
                <div><strong>${engagement.opens || 0}/${engagement.clicks || 0}/${engagement.replies || 0}</strong><span>Open/Click/Reply</span></div>
            </div>

            <div class="workflow-stage-list">
                ${stages.map(stage => `
                    <div class="workflow-stage status-${escapeAttr(stage.status || 'pending')}">
                        <span>${escapeHtml(stage.label)}</span>
                        <small>${escapeHtml(stage.detail || stage.status || '')}</small>
                    </div>
                `).join('')}
            </div>

            <div class="workflow-actions-row">
                <button class="btn btn-secondary" onclick="refreshAutonomousWorkflow('${escapeAttr(workflow.id)}')">
                    <i class="fas fa-sync-alt"></i> Refresh
                </button>
                <button class="btn btn-secondary" onclick="toggleVoiceAssistant('${escapeAttr(workflow.id)}', ${voiceEnabled ? 'false' : 'true'})">
                    <i class="fas fa-phone-volume"></i> ${voiceEnabled ? 'Disable Voice' : 'Enable Voice'}
                </button>
                ${workflow.draft_file_id ? `
                    <button class="btn btn-secondary" onclick="openDraftBatch('${escapeAttr(workflow.draft_file_id)}')">
                        <i class="fas fa-envelope-open-text"></i> Drafts
                    </button>
                ` : ''}
            </div>

            <div class="voice-status-line">
                <strong>Voice:</strong>
                ${Object.entries(voiceBreakdown).map(([key, count]) => `<span>${escapeHtml(formatActionLabel(key))}: ${count}</span>`).join('') || '<span>Disabled</span>'}
            </div>

            <div class="reply-classifier-panel">
                <label>Classify Reply</label>
                <div class="reply-classifier-controls">
                    <select id="replyLead-${escapeAttr(workflow.id)}">${leadOptions}</select>
                    <textarea id="replyBody-${escapeAttr(workflow.id)}" placeholder="Paste a prospect reply"></textarea>
                    <button class="btn btn-primary" onclick="classifyWorkflowReply('${escapeAttr(workflow.id)}')">
                        <i class="fas fa-brain"></i> Classify
                    </button>
                </div>
                <div id="replyResult-${escapeAttr(workflow.id)}" class="reply-result"></div>
            </div>
        </div>
    `;
}

async function refreshAutonomousWorkflow(workflowId) {
    try {
        const response = await apiRequest(`/autonomous-workflows/${workflowId}`);
        currentAutonomousWorkflow = response.workflow;
        await loadAutonomousWorkflows();
        showToast('Workflow refreshed.', 'success');
    } catch (error) {
        showToast('Failed to refresh workflow: ' + error.message, 'error');
    }
}

async function toggleVoiceAssistant(workflowId, enableVoice) {
    try {
        showLoading();
        const response = await apiRequest(`/autonomous-workflows/${workflowId}/voice/queue`, {
            method: 'POST',
            body: JSON.stringify({
                enable_voice: enableVoice,
                voice_min_revenue_score: 72,
                voice_provider: 'twilio_openai_realtime'
            })
        });
        currentAutonomousWorkflow = response.workflow;
        renderAutonomousWorkflows([response.workflow]);
        showToast(enableVoice ? 'Voice assistant enabled for warm leads.' : 'Voice assistant disabled.', 'success');
    } catch (error) {
        showToast('Voice update failed: ' + error.message, 'error');
    } finally {
        hideLoading();
    }
}

async function classifyWorkflowReply(workflowId) {
    const leadKey = document.getElementById(`replyLead-${workflowId}`)?.value;
    const body = document.getElementById(`replyBody-${workflowId}`)?.value || '';
    const resultEl = document.getElementById(`replyResult-${workflowId}`);
    if (!leadKey || !body.trim()) {
        showToast('Select a lead and paste a reply first.', 'warning');
        return;
    }

    try {
        const response = await apiRequest('/replies/classify', {
            method: 'POST',
            body: JSON.stringify({
                workflow_id: workflowId,
                lead_key: leadKey,
                body
            })
        });
        const c = response.classification || {};
        if (resultEl) {
            resultEl.innerHTML = `
                <span class="workflow-status-badge status-${escapeAttr(c.intent || 'unknown')}">${escapeHtml(formatActionLabel(c.intent || 'unknown'))}</span>
                <span>${escapeHtml(c.sentiment || 'neutral')} · confidence ${escapeHtml(String(c.confidence || 0))}</span>
                <span>Next: ${escapeHtml(formatActionLabel(c.next_action || 'manual_review'))}</span>
            `;
        }
        await loadAutonomousWorkflows();
    } catch (error) {
        showToast('Reply classification failed: ' + error.message, 'error');
    }
}

async function loadVoiceAssistantFlow() {
    const panel = document.getElementById('voiceFlowPanel');
    if (!panel) return;
    try {
        const flow = await apiRequest('/voice-assistant/recommended-flow');
        panel.style.display = 'block';
        panel.innerHTML = `
            <div class="voice-flow-header">
                <h3><i class="fas fa-phone-volume"></i> Optional Voice Assistant Flow</h3>
                <span>${escapeHtml(flow.recommended_provider || 'voice provider')}</span>
            </div>
            <div class="voice-rule-list">
                ${(flow.warm_lead_rules || []).map(rule => `<div>${escapeHtml(rule)}</div>`).join('')}
            </div>
            <div class="voice-flow-steps">
                ${(flow.stages || []).map(stage => `
                    <div>
                        <strong>${escapeHtml(formatActionLabel(stage.key || 'step'))}</strong>
                        <span>${escapeHtml(stage.label || '')}</span>
                    </div>
                `).join('')}
            </div>
        `;
    } catch (error) {
        showToast('Failed to load voice flow: ' + error.message, 'error');
    }
}

async function openDraftBatch(fileId) {
    showPage('emailDrafts');
    setTimeout(async () => {
        const select = document.getElementById('draftBatchSelect');
        if (select) {
            await loadDraftBatches();
            select.value = fileId;
            await loadDraftBatch();
        }
    }, 100);
}


// ==================== EMAIL DRAFTS PAGE ====================

let currentDraftFileId = null;
let currentDrafts = [];

async function loadDraftBatches() {
    try {
        const response = await apiRequest('/email-drafts');
        const select = document.getElementById('draftBatchSelect');
        select.innerHTML = '';

        const batches = response.batches || [];
        if (batches.length === 0) {
            select.innerHTML = '<option value="">No draft batches found</option>';
            document.getElementById('sendAllBtn').disabled = true;
            return;
        }

        batches.forEach((batchId, idx) => {
            const opt = document.createElement('option');
            opt.value = batchId;
            // Show a friendly name
            opt.textContent = batchId.replace(/^drafts_/, 'Batch ').replace(/_/g, ' ');
            if (idx === 0) opt.selected = true;
            select.appendChild(opt);
        });

        // Auto-load the newest batch
        currentDraftFileId = batches[0];
        loadDraftBatch();
    } catch (error) {
        showToast('Failed to load draft batches: ' + error.message, 'error');
    }
}

async function loadDraftBatch() {
    const select = document.getElementById('draftBatchSelect');
    const fileId = select.value;
    if (!fileId) return;

    currentDraftFileId = fileId;

    try {
        showLoading();
        const response = await apiRequest(`/email-drafts/${fileId}`);
        currentDrafts = response.drafts || [];
        renderDrafts(currentDrafts);
        updateDraftStats(currentDrafts);
    } catch (error) {
        showToast('Failed to load drafts: ' + error.message, 'error');
        document.getElementById('draftsContainer').innerHTML =
            '<p style="text-align:center; color:var(--text-muted); padding:40px 0;">Failed to load drafts.</p>';
    } finally {
        hideLoading();
    }
}

function updateDraftStats(drafts) {
    const statsBar = document.getElementById('draftsStats');
    if (!drafts.length) {
        statsBar.style.display = 'none';
        return;
    }
    statsBar.style.display = '';

    const total = drafts.length;
    const pending = drafts.filter(d => d.status === 'draft').length;
    const sent = drafts.filter(d => d.status === 'sent').length;
    const failed = drafts.filter(d => d.status === 'failed' || d.status === 'invalid_email').length;

    document.getElementById('draftsTotalCount').textContent = total;
    document.getElementById('draftsPendingCount').textContent = pending;
    document.getElementById('draftsSentCount').textContent = sent;
    document.getElementById('draftsFailedCount').textContent = failed;

    document.getElementById('sendAllBtn').disabled = pending === 0;
}

function getIntentScoreClass(score) {
    if (score >= 80) return 'score-hot';
    if (score >= 65) return 'score-high';
    if (score >= 45) return 'score-medium';
    return 'score-low';
}

function renderDrafts(drafts) {
    const container = document.getElementById('draftsContainer');

    if (!drafts.length) {
        container.innerHTML = '<p style="text-align:center; color:var(--text-muted); padding:40px 0;">No drafts in this batch.</p>';
        return;
    }

    container.innerHTML = drafts.map((d, idx) => {
        const isSent = d.status === 'sent';
        const isInvalid = d.status === 'invalid_email';
        const isFailed = d.status === 'failed';
        const disabled = isSent ? 'disabled' : '';
        const cardClass = isSent ? 'draft-sent' : isFailed ? 'draft-failed' : isInvalid ? 'draft-invalid' : '';
        const scoreClass = getIntentScoreClass(d.score || d.intent_score || 0);
        const scoreVal = d.score || d.intent_score || 0;
        const pipelineLabel = d.pipeline_source ? `<span class="draft-pipeline-badge">${d.pipeline_source.replace('pipeline', 'P')}</span>` : '';

        return `
        <div class="draft-card ${cardClass}" id="draft-${d.id}">
            <div class="draft-header">
                <div class="draft-lead-info">
                    <h3>${escapeHtml(d.lead_name || 'Unknown')}</h3>
                    <div class="draft-meta">
                        <span><i class="fas fa-briefcase"></i> ${escapeHtml(d.lead_title || 'N/A')}</span>
                        <span><i class="fas fa-building"></i> ${escapeHtml(d.lead_company || 'N/A')}</span>
                        <span><i class="fas fa-envelope"></i> ${escapeHtml(d.to_email || 'N/A')}</span>
                        ${d.linkedin_url ? `<a href="${d.linkedin_url}" target="_blank" style="color:var(--info);"><i class="fab fa-linkedin"></i> Profile</a>` : ''}
                        <span class="draft-intent-badge ${scoreClass}"><i class="fas fa-fire"></i> ${scoreVal}</span>
                        ${pipelineLabel}
                    </div>
                </div>
                <span class="draft-status-badge status-${d.status}">${d.status.replace('_', ' ')}</span>
            </div>

            <div class="draft-fields">
                <div class="draft-field">
                    <label>Subject</label>
                    <input type="text" id="subject-${d.id}" value="${escapeAttr(d.subject || '')}" ${disabled} />
                </div>
                <div class="draft-field">
                    <label>Body</label>
                    <textarea id="body-${d.id}" ${disabled}>${escapeHtml(d.body || '')}</textarea>
                </div>
            </div>

            <div class="draft-actions">
                ${isSent ? '<span class="send-status"><i class="fas fa-check-circle"></i> Sent</span>' : ''}
                ${isFailed && d.error ? `<span class="send-error"><i class="fas fa-exclamation-triangle"></i> ${escapeHtml(d.error)}</span>` : ''}
                ${isInvalid ? `<span class="send-error"><i class="fas fa-exclamation-triangle"></i> ${escapeHtml(d.error || 'Invalid email')}</span>` : ''}
                ${!isSent && !isInvalid ? `
                    <button class="btn btn-secondary" onclick="saveDraft('${d.id}')">
                        <i class="fas fa-save"></i> Save
                    </button>
                    <button class="btn btn-primary" onclick="sendOneDraft('${d.id}')">
                        <i class="fas fa-paper-plane"></i> Send
                    </button>
                ` : ''}
            </div>
        </div>`;
    }).join('');
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text == null ? '' : String(text);
    return div.innerHTML;
}

function escapeAttr(text) {
    return String(text == null ? '' : text).replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function safeExternalUrl(url) {
    const raw = String(url || '').trim();
    if (!raw || raw.toUpperCase() === 'N/A') return '';
    try {
        const normalized = raw.startsWith('http://') || raw.startsWith('https://') ? raw : (raw.startsWith('linkedin.com') ? `https://${raw}` : raw);
        const parsed = new URL(normalized);
        if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
            return parsed.toString();
        }
    } catch (_) {
        return '';
    }
    return '';
}

function renderAgenticAuditPanel(audit, leads) {
    const panel = document.getElementById('agenticAuditPanel');
    const summaryEl = document.getElementById('agenticAuditSummary');
    const notesEl = document.getElementById('agenticAuditNotes');
    const badgeEl = document.getElementById('agenticHarnessBadge');
    if (!panel || !summaryEl || !notesEl) return;

    const hasAudit = audit && (audit.harness_engine || audit.candidates_evaluated != null);
    if (!hasAudit) {
        panel.style.display = 'none';
        return;
    }
    panel.style.display = 'block';
    if (badgeEl) {
        badgeEl.textContent = `Retries: ${audit.retries_executed || 0} | Ready: ${audit.ready_to_engage_count ?? (leads || []).length}`;
    }
    const items = [
        { label: 'Candidates Evaluated', val: audit.candidates_evaluated || 0 },
        { label: 'Verified Prospects', val: audit.verified_count ?? (leads || []).length },
        { label: 'Ready to Engage', val: audit.ready_to_engage_count || 0 },
        { label: 'Filtered Defects', val: audit.rejected_count || 0 },
    ];
    for (const [reason, cnt] of Object.entries(audit.rejection_breakdown || {})) {
        items.push({ label: `Filtered: ${formatActionLabel(reason)}`, val: cnt });
    }
    summaryEl.innerHTML = items.map(it => `
        <div class="ri-breakdown-item">
            <span>${escapeHtml(it.label)}</span>
            <strong>${Number(it.val || 0)}</strong>
        </div>
    `).join('');

    const mods = [...(audit.pre_run_modifications || []), ...(audit.retry_history || [])];
    notesEl.innerHTML = mods.length
        ? `<strong>Agentic Self-Corrections:</strong> ${mods.map(m => escapeHtml(m)).join(' • ')}`
        : 'ICP &amp; signal freshness passed without query rewrites.';
}

async function loadObservabilityAndSuppressions() {
    const quotaEl = document.getElementById('obsQuotaSummary');
    const listEl = document.getElementById('suppressionListContainer');
    if (!quotaEl || !listEl) return;
    try {
        const [obs, supRes] = await Promise.all([
            apiRequest('/observability/summary'),
            apiRequest('/governance/suppressions?limit=100'),
        ]);
        const q = obs?.quota || {};
        const aq = obs?.agentic_quality || {};
        const jobs = obs?.jobs || {};
        quotaEl.innerHTML = `
            <div class="summary-stat" style="padding:12px;">
                <span class="stat-value" style="font-size:20px;">${Number(q.monthly_used || 0)} / ${Number(q.monthly_limit || 50)}</span>
                <span class="stat-label">Monthly Sends (${escapeHtml(String(q.tier || 'starter').toUpperCase())})</span>
            </div>
            <div class="summary-stat" style="padding:12px;">
                <span class="stat-value" style="font-size:20px;">${Number(q.daily_used || 0)} / ${Number(q.daily_limit || 15)}</span>
                <span class="stat-label">Daily Warmup Cap</span>
            </div>
            <div class="summary-stat" style="padding:12px;">
                <span class="stat-value" style="font-size:20px;">${Number(aq.ready_to_engage || 0)}</span>
                <span class="stat-label">Verified Ready Prospects</span>
            </div>
            <div class="summary-stat" style="padding:12px;">
                <span class="stat-value" style="font-size:20px;">${Number(jobs.completed || 0)}</span>
                <span class="stat-label">Completed Runs (${Number(aq.self_correction_retries || 0)} retries)</span>
            </div>
        `;
        const items = supRes?.suppressions || [];
        if (!items.length) {
            listEl.innerHTML = '<div style="font-size:12px;color:var(--text-muted);padding:8px;">No suppressed emails yet.</div>';
            return;
        }
        listEl.innerHTML = items.map(item => `
            <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 10px;border-bottom:1px solid rgba(255,255,255,0.06);font-size:13px;">
                <div>
                    <strong>${escapeHtml(item.email)}</strong>
                    <span style="margin-left:8px;color:var(--text-muted);font-size:11px;">${escapeHtml(item.reason || 'opt_out')}</span>
                </div>
                ${item.user_id != null ? `<button type="button" class="btn btn-secondary btn-sm" onclick="removeSuppressionEmail('${escapeAttr(item.email)}')" style="padding:4px 8px;font-size:11px;">Remove</button>` : '<span style="font-size:11px;color:var(--text-muted);">Global</span>'}
            </div>
        `).join('');
    } catch (err) {
        console.warn('Observability/suppression load skipped:', err.message);
    }
}

async function addSuppressionEmail() {
    const emailInput = document.getElementById('suppressionEmailInput');
    const reasonInput = document.getElementById('suppressionReasonInput');
    const email = (emailInput?.value || '').trim();
    const reason = (reasonInput?.value || 'manual_dnc').trim();
    if (!email) {
        showToast('Enter an email address to suppress', 'error');
        return;
    }
    try {
        await apiRequest('/governance/suppressions', {
            method: 'POST',
            body: JSON.stringify({ email, reason })
        });
        if (emailInput) emailInput.value = '';
        if (reasonInput) reasonInput.value = '';
        showToast(`${email} added to Do-Not-Contact list`, 'success');
        await loadObservabilityAndSuppressions();
    } catch (err) {
        showToast('Failed to add suppression: ' + err.message, 'error');
    }
}

async function removeSuppressionEmail(email) {
    try {
        await apiRequest(`/governance/suppressions?email=${encodeURIComponent(email)}`, {
            method: 'DELETE'
        });
        showToast(`Removed ${email} from suppression list`, 'success');
        await loadObservabilityAndSuppressions();
    } catch (err) {
        showToast('Failed to remove suppression: ' + err.message, 'error');
    }
}

async function saveDraft(draftId) {
    const subject = document.getElementById(`subject-${draftId}`).value;
    const body = document.getElementById(`body-${draftId}`).value;

    try {
        await apiRequest(`/email-drafts/${currentDraftFileId}/${draftId}`, {
            method: 'PUT',
            body: JSON.stringify({ subject, body })
        });
        showToast('Draft saved!', 'success');
    } catch (error) {
        showToast('Failed to save draft: ' + error.message, 'error');
    }
}

async function sendOneDraft(draftId) {
    // Save latest edits first
    const subject = document.getElementById(`subject-${draftId}`).value;
    const body = document.getElementById(`body-${draftId}`).value;

    try {
        showLoading();

        // Save edits
        await apiRequest(`/email-drafts/${currentDraftFileId}/${draftId}`, {
            method: 'PUT',
            body: JSON.stringify({ subject, body })
        });

        // Send
        const result = await apiRequest(`/email-drafts/${currentDraftFileId}/${draftId}/send`, {
            method: 'POST'
        });

        showToast(result.message || 'Email sent!', 'success');

        // Refresh the batch to reflect new status
        await loadDraftBatch();
        if (currentAutonomousWorkflow) {
            await loadAutonomousWorkflows();
        }

    } catch (error) {
        showToast('Send failed: ' + error.message, 'error');
        await loadDraftBatch();
    } finally {
        hideLoading();
    }
}

async function sendAllVisibleDrafts() {
    if (!currentDraftFileId) return;
    if (!confirm('Send ALL pending drafts? This will email every unsent draft in this batch.')) return;

    try {
        showLoading();
        const result = await apiRequest(`/email-drafts/${currentDraftFileId}/send-all`, {
            method: 'POST'
        });

        showToast(`Sent: ${result.sent}, Failed: ${result.failed}, Skipped: ${result.skipped}`, 'success');
        await loadDraftBatch();
        if (currentAutonomousWorkflow) {
            await loadAutonomousWorkflows();
        }
    } catch (error) {
        showToast('Send all failed: ' + error.message, 'error');
    } finally {
        hideLoading();
    }
}
