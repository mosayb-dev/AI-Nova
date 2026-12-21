(() => {
  'use strict';
  const root=document.documentElement;
  const $=s=>document.querySelector(s);
  const t=(fa,en)=>root.lang==='fa'?fa:en;
  const esc=value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const themeToggle=$('#themeToggle'),languageToggle=$('#languageToggle'),menuToggle=$('#menuToggle'),navigation=$('#navigation'),toast=$('#toast');
  const authOverlay=$('#authOverlay');
  let token=sessionStorage.getItem('ainova-token')||'';
  let currentUser=null,authReturnFocus=null;
  let conversationId=null,busy=false;
  const stored=(k,f)=>{try{return localStorage.getItem(k)||f}catch{return f}};
  const setStored=(k,v)=>{try{localStorage.setItem(k,v)}catch{}};
  function showToast(message){toast.textContent=message;toast.classList.add('show');setTimeout(()=>toast.classList.remove('show'),2800)}
  function setTheme(theme){root.dataset.theme=theme;themeToggle.textContent=theme==='dark'?'☀':'☾';setStored('ainova-theme',theme);document.querySelector('meta[name="theme-color"]')?.setAttribute('content',theme==='dark'?'#080f20':'#f3f7fc')}
  function setLanguage(language){const lang=language==='en'?'en':'fa';root.lang=lang;root.dir=lang==='fa'?'rtl':'ltr';languageToggle.textContent=lang==='fa'?'EN':'FA';document.querySelectorAll('[data-fa][data-en]').forEach(el=>el.textContent=el.dataset[lang]);document.querySelectorAll('[data-fa-placeholder][data-en-placeholder]').forEach(el=>el.placeholder=lang==='fa'?el.dataset.faPlaceholder:el.dataset.enPlaceholder);document.querySelectorAll('[data-fa-label][data-en-label]').forEach(el=>el.setAttribute('aria-label',lang==='fa'?el.dataset.faLabel:el.dataset.enLabel));document.title=lang==='fa'?'AI Nova | هوش مصنوعی، فراتر از تصور':'AI Nova | Beyond Imagination';setStored('ainova-language',lang);if($('#authTitle'))switchAuthTab($('.auth-tabs')?.dataset.activeTab||'login')}
  async function api(path,options={}){const headers={'Content-Type':'application/json',...(options.headers||{})};if(token)headers.Authorization=`Bearer ${token}`;const res=await fetch(path,{...options,headers});const data=await res.json().catch(()=>({detail:'پاسخ سرور قابل خواندن نیست.'}));if(!res.ok){const detail=data.detail;const message=typeof detail==='string'?detail:Array.isArray(detail)?detail.map(item=>item.msg||'ورودی نامعتبر').join('، '):`خطای سرور (${res.status})`;throw new Error(message)}return data}
  function authErrorMessage(error,mode){const value=String(error?.message||'');const en=root.lang==='en';if(value.includes('Email already registered'))return en?'This email is already registered. Please sign in.':'این ایمیل قبلاً ثبت شده است. وارد حساب شو.';if(value.includes('Incorrect email or password'))return en?'The email or password is incorrect.':'ایمیل یا گذرواژه درست نیست.';if(value.includes('تعداد تلاش'))return value;if(value.includes('Failed to fetch'))return en?'Could not connect to the server. Check that the backend is running.':'ارتباط با سرور برقرار نشد. اتصال Backend را بررسی کن.';return value||(mode==='register'?(en?'Could not create your account. Please try again.':'ساخت حساب انجام نشد. دوباره تلاش کن.'):(en?'Sign-in failed. Please try again.':'ورود انجام نشد. دوباره تلاش کن.'))}
  function setSubmitBusy(form,busy,label){const button=form.querySelector('button[type=submit]');if(!button)return;if(busy){button.dataset.originalLabel=button.textContent;button.disabled=true;button.setAttribute('aria-busy','true');button.textContent=root.lang==='fa'?'لطفاً صبر کن…':'Please wait…'}else{button.disabled=false;button.removeAttribute('aria-busy');button.textContent=button.dataset.originalLabel||label}}
  function setAuthMessage(message='',success=false){const node=$('#authMessage');node.textContent=message;node.classList.toggle('success',success)}
  function openAuth(tab='login'){authReturnFocus=document.activeElement;authOverlay.classList.add('open');authOverlay.setAttribute('aria-hidden','false');document.body.classList.add('auth-open');switchAuthTab(tab);setAuthMessage('');requestAnimationFrame(()=>$('#'+(tab==='login'?'loginEmail':'registerName'))?.focus())}
  function closeAuth(){authOverlay.classList.remove('open');authOverlay.setAttribute('aria-hidden','true');document.body.classList.remove('auth-open');if(authReturnFocus&&typeof authReturnFocus.focus==='function')authReturnFocus.focus();authReturnFocus=null}
  async function restoreSession(){if(!token){loadPricing();return}try{currentUser=await api('/api/auth/me');updateAccount();await loadPricing()}catch{token='';currentUser=null;sessionStorage.removeItem('ainova-token');updateAccount();loadPricing()}}
  function switchAuthTab(tab){const selected=tab==='register'?'register':'login';document.querySelectorAll('[data-auth-tab]').forEach(b=>{const active=b.dataset.authTab===selected;b.classList.toggle('active',active);b.setAttribute('aria-selected',active?'true':'false')});$('.auth-tabs')?.setAttribute('data-active-tab',selected);$('#loginForm').classList.toggle('hidden',selected!=='login');$('#registerForm').classList.toggle('hidden',selected!=='register');$('#authTitle').textContent=root.lang==='fa'?(selected==='login'?'ورود به حساب کاربری':'ساخت حساب AI Nova'):(selected==='login'?'Sign in to your account':'Create your AI Nova account');$('#authSubtitle').textContent=root.lang==='fa'?(selected==='login'?'برای ادامه، وارد حساب AI Nova شو.':'چند ثانیه تا ساخت حساب و شروع تجربه AI Nova فاصله داری.'):(selected==='login'?'Sign in to continue to AI Nova.':'Create an account and start exploring AI Nova.');setAuthMessage('')}
  function updateAccount(){const b=$('#accountButton');if(b)b.textContent=token?(root.lang==='fa'?'حساب من ✓':'My account ✓'):(root.lang==='fa'?'ورود / حساب':'Sign in');$('#logoutButton')?.classList.toggle('hidden',!token)}
  function addMessage(role,text,meta=''){const box=document.createElement('div');box.className=`chat-message ${role}`;const avatar=document.createElement('span');avatar.className='message-avatar';avatar.textContent=role==='user'?'●':'⚛';const bubble=document.createElement('div');bubble.className='bubble';const who=document.createElement('div');who.className='who';who.textContent=role==='user'?'شما':'AI Nova';const p=document.createElement('p');p.textContent=text;const m=document.createElement('div');m.className='meta';m.textContent=meta;bubble.append(who,p,m);box.append(avatar,bubble);$('#chatMessages').append(box);$('#chatMessages').scrollTop=$('#chatMessages').scrollHeight;return box}
  function setBusy(value){busy=value;$('#chatInput').disabled=value;$('#chatSendButton').disabled=value;$('#voiceInputButton').disabled=value;$('#chatSendButton').textContent=value?'…':'ارسال ↗'}
  async function sendChat(message){if(busy)return;if(!token){openAuth('login');$('#authMessage').textContent=root.lang==='fa'?'برای استفاده از گفت‌وگو ابتدا وارد حساب شو.':'Sign in to start chatting.';return}const text=message.trim();if(!text)return;addMessage('user',text);$('#chatInput').value='';setBusy(true);const pending=addMessage('assistant','در حال دریافت پاسخ از سرویس هوش مصنوعی…');try{const data=await api('/api/chat',{method:'POST',body:JSON.stringify({message:text,conversation_id:conversationId})});conversationId=data.conversation_id;pending.querySelector('.bubble p').textContent=data.answer;pending.querySelector('.meta').textContent=`${data.provider} · ${data.model} · مصرف امروز ${data.usage.daily_used}/${data.usage.daily_limit}`;const speakButton=document.createElement('button');speakButton.type='button';speakButton.className='speak-response-button';speakButton.textContent='🔊 خواندن پاسخ';speakButton.addEventListener('click',()=>speakText(data.answer));pending.querySelector('.bubble').append(speakButton);}catch(err){pending.querySelector('.bubble p').textContent=err.message;pending.querySelector('.meta')?.remove();showToast(err.message)}finally{setBusy(false);$('#chatInput').focus()}}
  setTheme(stored('ainova-theme','dark'));setLanguage(stored('ainova-language','fa'));updateAccount();restoreSession();
  themeToggle.addEventListener('click',()=>setTheme(root.dataset.theme==='dark'?'light':'dark'));
  languageToggle.addEventListener('click',()=>{setLanguage(root.lang==='fa'?'en':'fa');updateAccount()});
  menuToggle.addEventListener('click',()=>{navigation.classList.toggle('open');menuToggle.setAttribute('aria-expanded',navigation.classList.contains('open')?'true':'false')});
  navigation.querySelectorAll('a').forEach(a=>a.addEventListener('click',()=>navigation.classList.remove('open')));
  $('#accountButton').addEventListener('click',()=>token?showToast('حساب کاربری شما وارد شده است.'):openAuth('login'));
  $('#authClose').addEventListener('click',closeAuth);authOverlay.addEventListener('click',e=>{if(e.target===authOverlay)closeAuth()});
  authOverlay.addEventListener('keydown',event=>{
    if(event.key==='Escape'){event.preventDefault();closeAuth();return}
    if(event.key!=='Tab')return;
    const focusable=[...$('#authModal').querySelectorAll('button:not(:disabled),input:not(:disabled),a[href],[tabindex]:not([tabindex="-1"])')].filter(el=>el.offsetParent!==null);
    if(!focusable.length)return;
    const first=focusable[0],last=focusable[focusable.length-1];
    if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus()}
    else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus()}
  });
  $('#invoiceHistory').addEventListener('click',async event=>{const button=event.target.closest('[data-invoice-id]');if(!button)return;const popup=window.open('about:blank','_blank');if(!popup){showToast(t('برای نمایش فاکتور اجازه بازشدن پنجره جدید را بده.','Allow pop-ups to view the invoice.'));return}try{const response=await fetch(`/api/billing/invoices/${button.dataset.invoiceId}`,{headers:{Authorization:`Bearer ${token}`}});if(!response.ok)throw Error('نمایش فاکتور ناموفق بود.');popup.document.open();popup.document.write(await response.text());popup.document.close()}catch(error){popup.close();showToast(error.message)}});
  $('#copyReferralCode').addEventListener('click',async()=>{const code=$('#myReferralCode').textContent;if(!code||code==='—')return;try{await navigator.clipboard.writeText(code);showToast(t('کد دعوت کپی شد.','Referral code copied.'))}catch{showToast(t('کپی خودکار در این مرورگر در دسترس نیست.','Clipboard access is unavailable in this browser.'))}});
  $('#applyReferralForm').addEventListener('submit',async event=>{event.preventDefault();if(!token){openAuth('login');return}const referral_code=$('#referralCodeInput').value.trim();if(!referral_code)return;try{await api('/api/referrals/apply',{method:'POST',body:JSON.stringify({referral_code})});$('#referralStatus').textContent='کد دعوت با موفقیت اعمال شد.';$('#referralCodeInput').value='';await loadPricing()}catch(error){$('#referralStatus').textContent=error.message}});
  $('#logoutButton').addEventListener('click',()=>{
    if(!token)return;
    token='';currentUser=null;conversationId=null;sessionStorage.removeItem('ainova-token');updateAccount();loadPricing();loadSellerPortal();showToast(root.lang==='fa'?'از حساب کاربری خارج شدی.':'You have signed out.');
  });
  document.querySelectorAll('[data-auth-tab]').forEach(b=>b.addEventListener('click',()=>switchAuthTab(b.dataset.authTab)));
  $('#loginForm').addEventListener('submit',async e=>{e.preventDefault();const form=e.currentTarget;setAuthMessage('');setSubmitBusy(form,true);try{const d=await api('/api/auth/login',{method:'POST',body:JSON.stringify({email:$('#loginEmail').value.trim(),password:$('#loginPassword').value})});token=d.access_token;currentUser=d.user||null;sessionStorage.setItem('ainova-token',token);updateAccount();closeAuth();showToast(root.lang==='fa'?'با موفقیت وارد شدی.':'You are signed in.');loadPricing()}catch(err){setAuthMessage(authErrorMessage(err,'login'))}finally{setSubmitBusy(form,false,t('ورود به AI Nova','Sign in to AI Nova'))}});
  const registerName=$('#registerName'),registerEmail=$('#registerEmail'),registerPassword=$('#registerPassword'),registerConfirm=$('#registerPasswordConfirm');
  const emailPattern=/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
  const strongPassword=value=>value.length>=10&&/[a-z]/.test(value)&&/[A-Z]/.test(value)&&/\d/.test(value)&&/[^A-Za-z0-9]/.test(value);
  function passwordStrength(value){let n=0;if(value.length>=10)n++;if(/[a-z]/.test(value)&&/[A-Z]/.test(value))n++;if(/\d/.test(value))n++;if(/[^A-Za-z0-9]/.test(value))n++;return n}
  registerPassword.addEventListener('input',()=>{const n=passwordStrength(registerPassword.value);const bar=$('#passwordMeter span');bar.style.width=(n*25)+'%';bar.style.background=n<2?'#e46b78':n<4?'#e8b45d':'#36d6a0';$('#passwordMeter').setAttribute('aria-valuenow',String(n));$('#passwordMeter').setAttribute('aria-valuemin','0');$('#passwordMeter').setAttribute('aria-valuemax','4')});
  [registerName,registerEmail,registerPassword].forEach((el,i,arr)=>{el.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();if(el===registerName&&el.value.trim().length<2)return;if(el===registerEmail&&!emailPattern.test(el.value.trim()))return;if(el===registerPassword&&!strongPassword(el.value))return;(arr[i+1]||registerConfirm).focus()}})});
  registerName.addEventListener('blur',()=>{if(registerName.value.trim().length>=2&&registerEmail.value.trim()==='')registerEmail.focus()});
  registerEmail.addEventListener('blur',()=>{if(emailPattern.test(registerEmail.value.trim())&&registerPassword.value==='')registerPassword.focus()});
  document.querySelectorAll('[data-toggle-password]').forEach(button=>button.addEventListener('click',()=>{const input=document.getElementById(button.dataset.togglePassword);const visible=input.type==='password';input.type=visible?'text':'password';button.textContent=visible?'◎':'◉';button.setAttribute('aria-label',visible?t('مخفی‌کردن گذرواژه','Hide password'):t('نمایش گذرواژه','Show password'))}));
  $('#registerForm').addEventListener('submit',async e=>{e.preventDefault();const form=e.currentTarget;const name=registerName.value.trim(),email=registerEmail.value.trim();setAuthMessage('');if(name.length<2){setAuthMessage(t('نام و نام خانوادگی را کامل وارد کن.','Enter your full name.'));registerName.focus();return}if(!emailPattern.test(email)){setAuthMessage(t('ایمیل معتبر و کامل وارد کن.','Enter a valid email address.'));registerEmail.focus();return}if(!strongPassword(registerPassword.value)){setAuthMessage(t('گذرواژه باید حداقل ۱۰ نویسه و شامل حروف کوچک و بزرگ، عدد و نماد باشد.','Password must be at least 10 characters and include upper and lower case, a number and a symbol.'));registerPassword.focus();return}if(registerPassword.value!==registerConfirm.value){setAuthMessage(t('تکرار گذرواژه با گذرواژه یکسان نیست.','The passwords do not match.'));registerConfirm.focus();return}setSubmitBusy(form,true);try{const d=await api('/api/auth/register',{method:'POST',body:JSON.stringify({full_name:name,email,password:registerPassword.value})});token=d.access_token;currentUser=d.user||null;sessionStorage.setItem('ainova-token',token);updateAccount();closeAuth();showToast(t('حساب کاربری ساخته شد.','Your account has been created.'));loadPricing()}catch(err){setAuthMessage(authErrorMessage(err,'register'))}finally{setSubmitBusy(form,false,t('ساخت حساب کاربری','Create your account'))}});
  function speakText(text){
    if(!('speechSynthesis' in window)){showToast('پخش صوتی در این مرورگر پشتیبانی نمی‌شود.');return}
    window.speechSynthesis.cancel();const utterance=new SpeechSynthesisUtterance(text);utterance.lang=root.lang==='fa'?'fa-IR':'en-US';utterance.rate=1;window.speechSynthesis.speak(utterance);
  }
  let recognition=null,recognitionActive=false;
  const SpeechRecognition=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(SpeechRecognition){
    recognition=new SpeechRecognition();recognition.interimResults=true;recognition.continuous=false;
    recognition.onstart=()=>{recognitionActive=true;$('#voiceInputButton').classList.add('recording');$('#voiceInputButton').textContent='■'};
    recognition.onresult=event=>{let transcript='';for(let i=event.resultIndex;i<event.results.length;i++)transcript+=event.results[i][0].transcript;$('#chatInput').value=transcript};
    recognition.onerror=()=>showToast('تشخیص گفتار متوقف شد. مجوز میکروفون را بررسی کن.');
    recognition.onend=()=>{recognitionActive=false;$('#voiceInputButton').classList.remove('recording');$('#voiceInputButton').textContent='🎙'};
  }else{$('#voiceInputButton').disabled=true;$('#voiceInputButton').title='تشخیص گفتار در این مرورگر پشتیبانی نمی‌شود'}
  $('#voiceInputButton').addEventListener('click',()=>{if(!recognition)return;if(recognitionActive){recognition.stop();return}recognition.lang=root.lang==='fa'?'fa-IR':'en-US';try{recognition.start()}catch{showToast('میکروفون در حال استفاده است.')}});
  $('#chatForm').addEventListener('submit',e=>{e.preventDefault();sendChat($('#chatInput').value)});
  $('#chatInput').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();sendChat($('#chatInput').value)}});
  async function apiUpload(path,formData){
    const headers={};if(token)headers.Authorization=`Bearer ${token}`;
    const response=await fetch(path,{method:'POST',headers,body:formData});
    const data=await response.json().catch(()=>({detail:'پاسخ سرور قابل خواندن نیست.'}));
    if(!response.ok){const detail=data.detail;throw new Error(typeof detail==='string'?detail:Array.isArray(detail)?detail.map(x=>x.msg||'ورودی نامعتبر').join('، '):`خطای سرور (${response.status})`)}
    return data;
  }
  $('#imageGenerateButton').addEventListener('click',async()=>{
    if(!token){openAuth('login');setAuthMessage(t('برای تولید تصویر ابتدا وارد حساب شو.','Sign in to generate images.'));return}
    const prompt=$('#imagePrompt').value.trim();if(prompt.length<5){$('#imageGenerationStatus').textContent='توضیح تصویر باید حداقل ۵ نویسه باشد.';return}
    const button=$('#imageGenerateButton');button.disabled=true;$('#imageGenerationStatus').textContent='درخواست در حال پردازش است…';$('#imageGenerationResult').classList.add('hidden');
    try{const data=await api('/api/media/images/generate',{method:'POST',body:JSON.stringify({prompt,width:1024,height:1024})});$('#imageGenerationResult').src=data.image_url;$('#imageGenerationResult').classList.remove('hidden');$('#imageGenerationStatus').textContent=`تصویر آماده شد · هزینه تخمینی ${money(data.usage?.estimated_cost_toman)}`}
    catch(error){$('#imageGenerationStatus').textContent=error.message}
    finally{button.disabled=false}
  });
  let activeVideoJobId=null;
  $('#videoGenerateButton').addEventListener('click',async()=>{
    if(!token){openAuth('login');setAuthMessage('برای تولید ویدئو ابتدا وارد حساب شو.');return}
    const prompt=$('#videoPrompt').value.trim();if(prompt.length<10){$('#videoGenerationStatus').textContent='توضیح ویدئو باید حداقل ۱۰ نویسه باشد.';return}
    const button=$('#videoGenerateButton');button.disabled=true;$('#videoGenerationStatus').textContent='در حال ثبت درخواست…';$('#videoGenerationResult').classList.add('hidden');
    try{const data=await api('/api/media/videos/generate',{method:'POST',body:JSON.stringify({prompt,aspect_ratio:$('#videoAspect').value,duration:Number($('#videoDuration').value),resolution:$('#videoResolution').value,mode:$('#videoMode').value})});activeVideoJobId=data.job_id;videoPollAttempts=0;if(videoPollTimer)clearTimeout(videoPollTimer);$('#videoGenerationStatus').textContent=`درخواست #${data.job_id} ثبت شد · هزینه تخمینی ${money(data.estimated_cost_toman)} · وضعیت به‌صورت خودکار بررسی می‌شود.`;$('#videoCheckButton').classList.remove('hidden');pollVideoStatus()}
    catch(error){$('#videoGenerationStatus').textContent=error.message}
    finally{button.disabled=false}
  });
  let videoPollTimer=null,videoPollAttempts=0;
  async function pollVideoStatus(){
    if(!activeVideoJobId)return;
    const button=$('#videoCheckButton');button.disabled=true;
    try{
      const data=await api(`/api/media/videos/${activeVideoJobId}`);
      if(data.status==='Ready'&&data.video_url){$('#videoGenerationResult').src=data.video_url;$('#videoGenerationResult').classList.remove('hidden');$('#videoGenerationStatus').textContent='ویدئو آماده است.';button.classList.add('hidden');return}
      if(data.status==='Failed'){$('#videoGenerationStatus').textContent='تولید ویدئو ناموفق بود.';button.textContent='بررسی دوباره';return}
      $('#videoGenerationStatus').textContent=`وضعیت تولید: ${data.status} · بررسی خودکار ادامه دارد.`;
      if(videoPollAttempts++<60)videoPollTimer=setTimeout(pollVideoStatus,Math.max(8000,(data.retry_after_seconds||0)*1000));
      else{$('#videoGenerationStatus').textContent='بررسی خودکار متوقف شد؛ برای ادامه دکمه بررسی وضعیت را بزن.';button.textContent='بررسی وضعیت ویدئو'}
    }catch(error){$('#videoGenerationStatus').textContent=error.message;button.textContent='تلاش دوباره'}
    finally{button.disabled=false}
  }
  $('#videoCheckButton').addEventListener('click',()=>{if(videoPollTimer)clearTimeout(videoPollTimer);pollVideoStatus()});
  $('#documentAnalyzeButton').addEventListener('click',async()=>{
    if(!token){openAuth('login');setAuthMessage('برای تحلیل فایل ابتدا وارد حساب شو.');return}
    const file=$('#documentFile').files?.[0];if(!file){$('#documentAnalysisStatus').textContent='ابتدا یک فایل PDF، Word، Excel یا PowerPoint انتخاب کن.';return}
    const form=new FormData();form.append('file',file);form.append('prompt',$('#documentPrompt').value.trim()||'فایل را خلاصه کن و نکته‌های کلیدی را توضیح بده.');
    const button=$('#documentAnalyzeButton');button.disabled=true;$('#documentAnalysisStatus').textContent='فایل در حال ارسال و تحلیل است…';$('#documentAnalysisResult').classList.add('hidden');
    try{const data=await apiUpload('/api/media/analyze/ai',form);$('#documentAnalysisResult').textContent=data.answer||'پاسخی دریافت نشد.';$('#documentAnalysisResult').classList.remove('hidden');$('#documentAnalysisStatus').textContent=`تحلیل ${data.filename} با ${data.provider} / ${data.model} انجام شد.`}
    catch(error){$('#documentAnalysisStatus').textContent=error.message}
    finally{button.disabled=false}
  });
  let availableAgents=[];
  async function loadAgents(){
    const select=$('#agentSelect');if(!select)return;
    try{const data=await api('/api/agents');availableAgents=data.items||[];select.innerHTML='';if(!data.enabled||!availableAgents.length){const option=document.createElement('option');option.value='';option.textContent='دستیارها فعلاً غیرفعال هستند';select.append(option);$('#agentSendButton').disabled=true;return}availableAgents.forEach(agent=>{const option=document.createElement('option');option.value=agent.slug;option.textContent=agent.name;select.append(option)});$('#agentSendButton').disabled=false}
    catch(error){select.innerHTML='<option value="">دستیارها در دسترس نیستند</option>';$('#agentSendButton').disabled=true}
  }
  $('#agentSendButton').addEventListener('click',async()=>{
    if(!token){openAuth('login');setAuthMessage('برای استفاده از دستیارها ابتدا وارد حساب شو.');return}
    const slug=$('#agentSelect').value,message=$('#agentMessage').value.trim();if(!slug||message.length<1){$('#agentChatStatus').textContent='دستیار و سؤال را انتخاب کن.';return}
    const button=$('#agentSendButton');button.disabled=true;$('#agentChatStatus').textContent='دستیار در حال آماده‌سازی پاسخ است…';$('#agentChatAnswer').classList.add('hidden');
    try{const data=await api(`/api/agents/${encodeURIComponent(slug)}/chat`,{method:'POST',body:JSON.stringify({message})});$('#agentChatAnswer').textContent=data.answer||'';$('#agentChatAnswer').classList.remove('hidden');$('#agentChatStatus').textContent=`${data.agent.name} · ${data.provider} / ${data.model}${data.sources?.length?` · منابع: ${data.sources.join('، ')}`:''}`}
    catch(error){$('#agentChatStatus').textContent=error.message}
    finally{button.disabled=false}
  });

  $('#documentCreateButton').addEventListener('click',async()=>{
    if(!token){openAuth('login');setAuthMessage('برای ساخت فایل ابتدا وارد حساب شو.');return}
    const title=$('#documentTitle').value.trim(),content=$('#documentContent').value.trim(),format=$('#documentFormat').value;
    if(!content){$('#documentCreateStatus').textContent='محتوای فایل را وارد کن.';return}
    const button=$('#documentCreateButton');button.disabled=true;$('#documentCreateStatus').textContent='در حال ساخت فایل…';
    try{
      const response=await fetch('/api/media/create',{method:'POST',headers:{'Content-Type':'application/json','Authorization':`Bearer ${token}`},body:JSON.stringify({title,content,format})});
      if(!response.ok){const data=await response.json().catch(()=>({}));throw new Error(typeof data.detail==='string'?data.detail:`خطای سرور (${response.status})`)}
      const blob=await response.blob();const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download=`${(title||'ainova-document').replace(/[^\p{L}\p{N}_-]+/gu,'-')}.${format}`;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);$('#documentCreateStatus').textContent='فایل ساخته شد و دریافت آن آغاز شد.';
    }catch(error){$('#documentCreateStatus').textContent=error.message}
    finally{button.disabled=false}
  });


  const money=value=>`${Number(value||0).toLocaleString(root.lang==='fa'?'fa-IR':'en-US')} تومان`;
  let marketplaceItems=[],marketplaceCategories=[],marketplaceCategory='';
  async function loadPricing(){
    const rootNode=$('#planCards');
    try{
      const data=await api('/api/billing/plans');
      rootNode.replaceChildren();
      (data.items||[]).forEach(plan=>{
        const card=document.createElement('article');card.className='plan-live-card';
        const free=Number(plan.price_toman)===0;
        card.innerHTML=`<span class="section-kicker">${esc(plan.code||'AI NOVA PLAN')}</span><h3>${esc(plan.name)}</h3><p>${esc(plan.description||'')}</p><div class="plan-live-price">${money(plan.price_toman)}</div><div class="plan-live-meta"><span>سهمیه روزانه</span><b>${Number(plan.daily_message_limit||0).toLocaleString('fa-IR')} پیام</b></div><div class="plan-live-meta"><span>مدت اعتبار</span><b>${Number(plan.duration_days||30).toLocaleString('fa-IR')} روز</b></div><button class="primary-button" data-subscribe-plan="${Number(plan.id)}" ${free?'disabled':''}>${free?'پلن پایه':'خرید اشتراک'}</button>`;
        rootNode.append(card);
      });
      if(!rootNode.children.length)rootNode.innerHTML='<div class="empty-state compact"><h3>هنوز پلنی منتشر نشده است</h3><p>مدیر می‌تواند پلن‌ها را از پنل مدیریت ایجاد کند.</p></div>';
    }catch(error){rootNode.innerHTML=`<div class="empty-state compact"><h3>دریافت پلن‌ها ناموفق بود</h3><p>${esc(error.message)}</p></div>`}
    try{const payment=await api('/api/billing/payment-instructions');$('#paymentInstructions').textContent=payment.instructions||'اطلاعات پرداخت تنظیم نشده است.'}catch{$('#paymentInstructions').textContent='اطلاعات پرداخت در حال حاضر در دسترس نیست.'}
    if(token){
      $('#topupForm').classList.remove('hidden');
      try{const data=await api('/api/billing/me');$('#walletBalance').textContent=money(data.wallet?.balance_toman);$('#walletSummary').textContent=data.subscription?`اشتراک فعال: ${data.subscription.plan_name} · اعتبار تا ${data.subscription.expires_at||'نامشخص'}`:'حساب کاربری فعال است؛ برای خرید اشتراک کیف پول را شارژ کن.';const topups=await api('/api/billing/topups');const history=$('#topupHistory');history.replaceChildren();if(topups.items?.length){const heading=document.createElement('b');heading.textContent='تاریخچه درخواست‌های شارژ';history.append(heading);topups.items.forEach(item=>{const row=document.createElement('p');const status=item.status==='approved'?'تأییدشده':item.status==='rejected'?'ردشده':'در انتظار بررسی';row.textContent=`#${item.id} · ${money(item.amount_toman)} · ${status}`;history.append(row)})}const invoices=await api('/api/billing/invoices');const invoiceRoot=$('#invoiceHistory');invoiceRoot.replaceChildren();if(invoices.items?.length){const heading=document.createElement('b');heading.textContent='فاکتور تراکنش‌ها';invoiceRoot.append(heading);invoices.items.slice(0,12).forEach(item=>{const row=document.createElement('p');const label=document.createElement('span');label.textContent=`#${item.id} · ${money(Math.abs(Number(item.amount_toman||0)))} · ${item.transaction_type}`;const button=document.createElement('button');button.type='button';button.className='text-button';button.textContent='نمایش فاکتور';button.dataset.invoiceId=item.id;row.append(label,button);invoiceRoot.append(row)})}const referral=await api('/api/referrals/me');$('#myReferralCode').textContent=referral.referral_code||'—';$('#referralSummary').textContent=`دعوت موفق: ${referral.referrals_count} · پاداش: ${money(referral.referral_rewards_toman)} · امتیاز وفاداری: ${Number(referral.loyalty_points||0).toLocaleString('fa-IR')}`}
      catch(error){$('#walletBalance').textContent='—';$('#walletSummary').textContent=error.message}
    }else{$('#topupForm').classList.add('hidden');$('#walletBalance').textContent='—';$('#walletSummary').textContent='برای مشاهده موجودی و خرید اشتراک وارد حساب شو.';$('#myReferralCode').textContent='—';$('#referralSummary').textContent='برای مشاهده کد دعوت و امتیازها وارد حساب شو.';$('#invoiceHistory').replaceChildren()}
    if(token)await loadSellerPortal();
  }
  $('#planCards').addEventListener('click',async event=>{
    const button=event.target.closest('[data-subscribe-plan]');if(!button)return;
    if(!token){openAuth('login');setAuthMessage('برای خرید اشتراک ابتدا وارد حساب شو.');return}
    button.disabled=true;const original=button.textContent;button.textContent='در حال ثبت…';
    try{const data=await api('/api/billing/subscribe',{method:'POST',body:JSON.stringify({plan_id:Number(button.dataset.subscribePlan)})});showToast(`اشتراک ${data.plan} فعال شد.`);await loadPricing()}
    catch(error){showToast(error.message)}finally{button.disabled=false;button.textContent=original}
  });
  $('#topupForm').addEventListener('submit',async event=>{
    event.preventDefault();if(!token){openAuth('login');return}
    const amount=Number($('#topupAmount').value),receipt=$('#topupReceipt').value.trim();
    if(!Number.isInteger(amount)||amount<1000||amount>500000000){$('#topupStatus').textContent='مبلغ شارژ معتبر نیست.';return}
    if(!/^https?:\/\//i.test(receipt)){$('#topupStatus').textContent='لینک معتبر رسید را وارد کن.';return}
    const button=event.currentTarget.querySelector('button[type=submit]');button.disabled=true;
    try{const result=await api('/api/billing/topups',{method:'POST',body:JSON.stringify({amount_toman:amount,receipt_url:receipt})});$('#topupStatus').textContent=`درخواست شارژ #${result.topup_id} ثبت شد و پس از بررسی مدیر به کیف پول اضافه می‌شود.`;event.currentTarget.reset();await loadPricing()}
    catch(error){$('#topupStatus').textContent=error.message}
    finally{button.disabled=false}
  });
  function renderMarketplaceFilters(categories){
    marketplaceCategories=categories||[];
    const rootNode=$('#marketplaceFilters');rootNode.replaceChildren();
    const items=[{slug:'',name:'همه محصولات'},...(categories||[])];
    items.forEach(category=>{const button=document.createElement('button');button.type='button';button.textContent=category.name;button.dataset.category=category.slug;button.classList.toggle('active',marketplaceCategory===category.slug);button.addEventListener('click',()=>{marketplaceCategory=category.slug;renderMarketplaceFilters(categories);renderMarketplaceProducts()});rootNode.append(button)});
  }
  function renderMarketplaceProducts(){
    const rootNode=$('#marketplaceProducts');rootNode.replaceChildren();
    const items=marketplaceItems.filter(item=>!marketplaceCategory||item.category===marketplaceCategory);
    if(!items.length){rootNode.innerHTML='<div class="empty-state compact"><div class="empty-icon">◇</div><h3>در این دسته محصولی منتشر نشده است</h3><p>محصولات پس از تنظیم قیمت و فعال‌سازی توسط مدیر نمایش داده می‌شوند.</p></div>';return}
    items.forEach(product=>{
      const card=document.createElement('article');card.className='market-product-card';
      const visual=product.image_url?`<img src="${esc(product.image_url)}" alt="${esc(product.name)}" loading="lazy">`:'✧';
      const duration=product.product_type==='subscription'?`<span>${Number(product.duration_days||30).toLocaleString('fa-IR')} روز</span>`:'';
      card.innerHTML=`<div class="market-product-visual">${visual}</div><div class="market-product-badges"><span>${esc(product.category_name||product.category)}</span>${duration}</div><h3>${esc(product.name)}</h3><p>${esc(product.description||'')}</p><div class="market-product-price">${money(product.price_toman)}</div><p>ارائه‌دهنده: ${esc(product.seller_name||'AI Nova')}</p><button class="primary-button" data-buy-product="${Number(product.id)}" ${Number(product.price_toman)<=0?'disabled':''}>${Number(product.price_toman)<=0?'به‌زودی':'خرید از کیف پول'}</button>`;
      rootNode.append(card);
    });
  }
  async function loadMarketplace(){
    try{const [categories,products]=await Promise.all([api('/api/marketplace/categories'),api('/api/marketplace/products?limit=100')]);marketplaceItems=products.items||[];renderMarketplaceFilters(categories.items||[]);renderMarketplaceProducts();await loadSellerPortal()}
    catch(error){$('#marketplaceProducts').innerHTML=`<div class="empty-state compact"><h3>فروشگاه در دسترس نیست</h3><p>${esc(error.message)}</p></div>`}
  }
  $('#marketplaceProducts').addEventListener('click',async event=>{
    const button=event.target.closest('[data-buy-product]');if(!button)return;
    if(!token){openAuth('login');setAuthMessage('برای خرید محصول ابتدا وارد حساب شو.');return}
    if(!confirm('هزینه محصول از موجودی کیف پولت کسر شود؟'))return;
    button.disabled=true;
    try{const result=await api('/api/marketplace/orders',{method:'POST',body:JSON.stringify({product_id:Number(button.dataset.buyProduct),quantity:1})});showToast(`سفارش #${result.order_id} ثبت شد.`);await loadPricing();await loadMarketplace()}
    catch(error){showToast(error.message)}finally{button.disabled=false}
  });
  async function loadMyOrders(){
    const rootNode=$('#marketplaceOrders');if(!token){openAuth('login');setAuthMessage('برای مشاهده سفارش‌ها وارد حساب شو.');return}
    rootNode.classList.remove('hidden');rootNode.innerHTML='<p>در حال دریافت سفارش‌ها…</p>';
    try{const data=await api('/api/marketplace/orders');rootNode.replaceChildren();const title=document.createElement('h3');title.textContent='سفارش‌های من';rootNode.append(title);if(!data.items?.length){const empty=document.createElement('p');empty.textContent='هنوز سفارشی ثبت نکرده‌ای.';rootNode.append(empty);return}data.items.forEach(order=>{const row=document.createElement('div');row.className='market-order-row';const name=document.createElement('b');name.textContent=`#${order.id} · ${order.product_name}`;const status=document.createElement('span');status.textContent=order.status==='completed'?'تحویل‌شده':order.status==='cancelled'?'لغوشده':order.status==='processing'?'در حال انجام':'در انتظار تحویل';const price=document.createElement('span');price.textContent=money(order.total_toman);row.append(name,status,price);if(order.delivery_note){const note=document.createElement('p');note.textContent=order.delivery_note;note.style.gridColumn='1/-1';row.append(note)}rootNode.append(row)})}
    catch(error){rootNode.textContent=error.message}
  }
  async function loadSellerPortal(){
    const form=$('#sellerApplyForm'),dashboard=$('#sellerDashboard'),status=$('#sellerStatus');
    if(!token){form.classList.add('hidden');dashboard.classList.add('hidden');status.textContent='برای فروشندگی وارد شو';return}
    try{
      const profile=await api('/api/marketplace/seller/me');
      if(!profile.is_seller){status.textContent='هنوز درخواست نداده‌ای';form.classList.remove('hidden');dashboard.classList.add('hidden');return}
      status.textContent=profile.status==='approved'?'فروشنده تأییدشده':profile.status==='pending'?'در انتظار بررسی':'درخواست رد شده';
      if(profile.status==='approved'){
        form.classList.add('hidden');dashboard.classList.remove('hidden');
        $('#sellerProductCategory').innerHTML=marketplaceCategories.map(item=>`<option value="${esc(item.slug)}">${esc(item.name)}</option>`).join('');
        await Promise.all([loadSellerProducts(),loadSellerOrders()]);
      }else{dashboard.classList.add('hidden');form.classList.toggle('hidden',profile.status==='pending');$('#sellerDisplayName').value=profile.display_name||'';$('#sellerDescription').value=profile.description||''}
    }catch(error){status.textContent=error.message;form.classList.add('hidden');dashboard.classList.add('hidden')}
  }
  async function loadSellerProducts(){
    const data=await api('/api/marketplace/seller/products');const rootNode=$('#sellerProducts');rootNode.replaceChildren();
    (data.items||[]).forEach(item=>{const card=document.createElement('article');const heading=document.createElement('h5');heading.textContent=item.name;const meta=document.createElement('p');meta.textContent=`${money(item.price_toman)} · ${item.is_active?'فعال':'غیرفعال'}`;const description=document.createElement('p');description.textContent=item.description||'';card.append(heading,meta,description);rootNode.append(card)});
    if(!rootNode.children.length)rootNode.textContent='هنوز محصولی ثبت نکرده‌ای.';
  }
  async function loadSellerOrders(){
    const data=await api('/api/marketplace/seller/orders');const rootNode=$('#sellerOrders');rootNode.replaceChildren();
    (data.items||[]).forEach(order=>{const card=document.createElement('article');const heading=document.createElement('h5');heading.textContent=`سفارش #${order.id} · ${order.product_name}`;const meta=document.createElement('p');meta.textContent=`${money(order.total_toman)} · ${order.status}`;card.append(heading,meta);if(['pending','processing'].includes(order.status)){const complete=document.createElement('button');complete.className='primary-button';complete.textContent='تکمیل و تحویل';complete.addEventListener('click',()=>sellerCompleteOrder(order.id));card.append(complete)}rootNode.append(card)});
    if(!rootNode.children.length)rootNode.textContent='هنوز سفارشی برای فروشگاهت ثبت نشده است.';
  }
  async function sellerCompleteOrder(id){
    const delivery_note=prompt('اطلاعات تحویل یا کد فعال‌سازی را وارد کن:')||'';if(!delivery_note.trim())return;
    try{await api(`/api/marketplace/seller/orders/${id}`,{method:'PUT',body:JSON.stringify({status:'completed',delivery_note})});showToast('سفارش تکمیل شد و برای تسویه ثبت شد.');await loadSellerOrders()}catch(error){showToast(error.message)}
  }
  $('#sellerApplyForm').addEventListener('submit',async event=>{
    event.preventDefault();if(!token){openAuth('login');return}
    try{await api('/api/marketplace/seller/apply',{method:'POST',body:JSON.stringify({display_name:$('#sellerDisplayName').value.trim(),description:$('#sellerDescription').value.trim()})});showToast('درخواست فروشندگی برای بررسی ارسال شد.');await loadSellerPortal()}
    catch(error){showToast(error.message)}
  });
  $('#sellerProductForm').addEventListener('submit',async event=>{
    event.preventDefault();
    const payload={name:$('#sellerProductName').value.trim(),description:$('#sellerProductDescription').value.trim(),category:$('#sellerProductCategory').value,price_toman:Number($('#sellerProductPrice').value),inventory:Number($('#sellerProductInventory').value),image_url:$('#sellerProductImage').value.trim()||null,is_active:true,product_type:$('#sellerProductType').value,delivery_mode:'manual',delivery_instructions:'',duration_days:Number($('#sellerProductDuration').value),track_inventory:Number($('#sellerProductInventory').value)>0};
    try{await api('/api/marketplace/seller/products',{method:'POST',body:JSON.stringify(payload)});showToast('محصول برای نمایش در فروشگاه ثبت شد.');event.currentTarget.reset();$('#sellerProductDuration').value='30';await loadSellerProducts()}
    catch(error){showToast(error.message)}
  });
  $('#myOrdersButton').addEventListener('click',()=>{const panel=$('#marketplaceOrders');if(!panel.classList.contains('hidden')){panel.classList.add('hidden');return}loadMyOrders()});
  loadPricing();loadMarketplace();loadAgents();

  $('#year').textContent=new Date().getFullYear();
  const visual=$('.hero-visual');if(visual&&!matchMedia('(prefers-reduced-motion: reduce)').matches){visual.addEventListener('pointermove',e=>{const r=visual.getBoundingClientRect();const x=(e.clientX-r.left)/r.width-.5;const y=(e.clientY-r.top)/r.height-.5;visual.style.transform=`rotateY(${x*7}deg) rotateX(${-y*6}deg)`});visual.addEventListener('pointerleave',()=>visual.style.transform='')}
  fetch('/api/health').then(r=>r.json()).then(d=>{const status=$('.core-status span:last-child');if(status&&d.status==='ok')status.textContent=root.lang==='fa'?'هسته Backend متصل':'Backend core online'}).catch(()=>{});
  // Scroll progress, reveal-on-scroll and in-page search
  const progress=$('#scrollProgress');
  const updateProgress=()=>{const max=document.documentElement.scrollHeight-innerHeight;const value=max>0?scrollY/max:0;if(progress)progress.style.transform=`scaleX(${value})`};
  addEventListener('scroll',updateProgress,{passive:true});updateProgress();
  const revealNodes=document.querySelectorAll('.section-heading,.feature-card,.journey-card,.article-card,.step-card,.support-card');
  revealNodes.forEach(node=>node.classList.add('reveal'));
  if('IntersectionObserver'in window){const observer=new IntersectionObserver(entries=>entries.forEach(entry=>{if(entry.isIntersecting){entry.target.classList.add('is-visible');observer.unobserve(entry.target)}}),{threshold:.12});revealNodes.forEach(node=>observer.observe(node))}else revealNodes.forEach(node=>node.classList.add('is-visible'));
  const searchOverlay=$('#searchOverlay'),searchInput=$('#siteSearch'),searchResults=$('#searchResults');
  function closeSearch(){searchOverlay?.classList.remove('open');searchOverlay?.setAttribute('aria-hidden','true')}
  $('#searchToggle')?.addEventListener('click',()=>{searchOverlay.classList.add('open');searchOverlay.setAttribute('aria-hidden','false');setTimeout(()=>searchInput.focus(),80)});
  $('#searchClose')?.addEventListener('click',closeSearch);searchOverlay?.addEventListener('click',e=>{if(e.target===searchOverlay)closeSearch()});
  searchInput?.addEventListener('input',()=>{const q=searchInput.value.trim().toLocaleLowerCase();searchResults.replaceChildren();if(!q)return;const candidates=[...document.querySelectorAll('main h1,main h2,main h3,main p,main a')].filter(el=>el.textContent.trim().length>4);const found=candidates.filter(el=>el.textContent.toLocaleLowerCase().includes(q)).slice(0,8);found.forEach(el=>{const link=document.createElement('a');link.href=el.closest('section')?.id?`#${el.closest('section').id}`:'#home';link.textContent=el.textContent.trim().slice(0,100);link.addEventListener('click',closeSearch);searchResults.append(link)});if(!found.length){const empty=document.createElement('p');empty.textContent='نتیجه‌ای پیدا نشد.';empty.className='connection-label';searchResults.append(empty)}});
  document.addEventListener('keydown',e=>{if(e.key==='Escape'){closeSearch();if(authOverlay.classList.contains('open'))closeAuth();return}if(e.key==='Tab'&&authOverlay.classList.contains('open')){const items=[...authOverlay.querySelectorAll('button:not(:disabled),input:not(:disabled),[tabindex]:not([tabindex="-1"])')].filter(el=>el.offsetParent!==null);if(!items.length)return;const first=items[0],last=items[items.length-1];if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus()}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}}});
    if('serviceWorker'in navigator&&location.protocol.startsWith('http'))window.addEventListener('load',()=>navigator.serviceWorker.register('sw.js').catch(()=>{}));
})();
