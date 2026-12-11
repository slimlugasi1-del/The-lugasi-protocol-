const networkToggle=document.querySelector('#networkToggle');
const runtimePanel=document.querySelector('.runtime-panel');
const networkStatus=document.querySelector('#networkStatus');
const routeMessage=document.querySelector('#routeMessage');
const memoryBudget=document.querySelector('#memoryBudget');
const workloadType=document.querySelector('#workloadType');
const modelProfiles=document.querySelector('#modelProfiles');
const promptInput=document.querySelector('#promptInput');
const runPromptButton=document.querySelector('#runPrompt');
const executionResult=document.querySelector('#executionResult');
let routeRequestId=0;
let cloudConfigured=false;
let localConfigured=false;

function requestBody(prompt){
  return{
    memory_budget_gb:Number(memoryBudget.value),
    workload:workloadType.value,
    network_available:networkToggle.getAttribute('aria-pressed')!=='true',
    ...(prompt===undefined?{}:{prompt})
  };
}

async function apiRequest(path,payload){
  const response=await fetch(path,{
    method:payload?'POST':'GET',
    headers:payload?{'Content-Type':'application/json'}:{},
    body:payload?JSON.stringify(payload):undefined
  });
  let data;
  try{data=await response.json()}catch{throw new Error('The local runtime returned an invalid response.')}
  if(!response.ok)throw new Error(data.error||`Local runtime request failed (${response.status}).`);
  return data;
}

function showNetworkStatus(){
  const offline=networkToggle.getAttribute('aria-pressed')==='true';
  const providers=[
    cloudConfigured?'OpenRouter ready':'OpenRouter not configured',
    localConfigured?'local model ready':'local model not configured'
  ];
  networkStatus.innerHTML=`<span class="live-dot"></span>${offline?'SIMULATED OFFLINE · ':'ROUTER ONLINE · '}${providers.join(' · ')}`;
}

function renderProfiles(models){
  modelProfiles.replaceChildren();
  for(const model of models){
    const row=document.createElement('div');
    row.className='profile-row';
    const name=document.createElement('span');
    name.textContent=model.name;
    const size=document.createElement('span');
    size.textContent=`${model.local_size} GB local`;
    row.append(name,size);
    modelProfiles.append(row);
  }
}

async function loadHistory(){
  const historyList=document.querySelector('#routeHistory');
  try{
    const {history}=await apiRequest('/api/history');
    historyList.replaceChildren();
    for(const entry of history){
      const item=document.createElement('div');
      item.className='history-row';
      const summary=document.createElement('span');
      summary.textContent=`${entry.route.toUpperCase()} · ${entry.workload} · ${entry.memory_budget_gb} GB`;
      const model=document.createElement('span');
      model.textContent=entry.model_name||'No model fit';
      item.append(summary,model);
      historyList.append(item);
    }
    historyList.hidden=history.length===0;
  }catch(error){
    historyList.hidden=false;
    historyList.textContent=`Route history unavailable: ${error.message}`;
  }
}

async function updateRoutePreview(){
  const requestId=++routeRequestId;
  try{
    const route=await apiRequest('/api/route',requestBody());
    if(requestId!==routeRequestId)return;
    const memory=route.estimated_memory_gb===null
      ?'No model selected.'
      :`Estimated ${route.memory_scope} memory: ${route.estimated_memory_gb} GB.`;
    routeMessage.textContent=`${route.route.toUpperCase()} · ${route.reason} ${memory}`;
  }catch(error){
    if(requestId===routeRequestId)routeMessage.textContent=error.message;
  }
}

async function loadRuntime(){
  try{
    const [health,catalog]=await Promise.all([
      apiRequest('/api/health'),
      apiRequest('/api/models')
    ]);
    cloudConfigured=health.cloud_configured;
    localConfigured=health.local_configured;
    renderProfiles(catalog.models);
    showNetworkStatus();
    await loadHistory();
  }catch(error){
    modelProfiles.textContent='Start the local runtime to load model profiles.';
    networkStatus.textContent='ROUTER OFFLINE';
    routeMessage.textContent=`${error.message} Start the app with: python3 server.py`;
  }
  updateRoutePreview();
}

networkToggle.addEventListener('click',()=>{
  const offline=networkToggle.getAttribute('aria-pressed')!=='true';
  networkToggle.setAttribute('aria-pressed',String(offline));
  runtimePanel.classList.toggle('is-offline',offline);
  networkToggle.textContent=offline?'Restore connectivity →':'Simulate offline mode →';
  showNetworkStatus();
  updateRoutePreview();
});

memoryBudget.addEventListener('change',updateRoutePreview);
workloadType.addEventListener('change',updateRoutePreview);

runPromptButton.addEventListener('click',async()=>{
  const prompt=promptInput.value.trim();
  if(!prompt){
    executionResult.textContent='Enter a request to test the selected route.';
    executionResult.className='execution-result visible error';
    return;
  }
  runPromptButton.disabled=true;
  runPromptButton.textContent='Running…';
  executionResult.textContent='Routing request without saving its contents…';
  executionResult.className='execution-result visible';
  try{
    const result=await apiRequest('/api/chat',requestBody(prompt));
    const actualModel=result.execution?.provider_model||result.model?.name||'No model';
    executionResult.textContent=`${result.route.toUpperCase()} · ${actualModel}\n\n${result.response}`;
    executionResult.className='execution-result visible';
    await loadHistory();
  }catch(error){
    executionResult.textContent=error.message;
    executionResult.className='execution-result visible error';
  }finally{
    runPromptButton.disabled=false;
    runPromptButton.innerHTML='Route and run <span>↗</span>';
  }
});

networkStatus.innerHTML='<span class="live-dot"></span>CONNECTING TO LOCAL ROUTER';
loadRuntime();
