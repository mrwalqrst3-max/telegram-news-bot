السلام عليكم ورحمة الله وبركاته، حياكم الله جميعاً.

أهلاً وسهلاً بكم متابعي قناة Obsidian Vanguard.

إليك هذا المستجد في أخبار التقنيات اليوم.

وكيل برمجي بلا إنسان ولا متصفح: وصول مُحكَم للنماذج عبر Amazon Bedrock AgentCore

نشرت مدونة AWS في 29 ديسمبر مقالاً يشرح كيف تحصل وكلاء البرمجة التي تعمل بلا إشراف، في خطوط التكامل المستمر أو رداً على تذكرة، على هوية خاصة بها ووصول منظّم إلى النماذج، بلا تسجيل دخول تفاعلي.

1. المشكلة: الوكيل غير المراقب يحتاج هوية جهاز مستقلة، ولا شيء في مساره يجوز أن يعتمد على تسجيل دخول بالمتصفح.
2. الحل: منح بيانات اعتماد العميل في OAuth 2.0، تدفّق آلة-إلى-آلة: تسجّل كل وكيل أو فئة وكلاء كعميل في مزوّد الهوية، فيستبدل معرّفه وسرّه برمز JWT قصير العمر.
3. المكسب: لا إنسان في الحلقة (نداء HTTPS واحد)، وهوية واحدة مع بقية الأحمال مثل Okta أو Cognito، وصلاحيات Bedrock على دور البوابة وحده، ونطاق ضيق يُلغى بتعطيل عميل واحد.
4. AgentCore Gateway بوابة مُدارة: تتحقق من الرمز عبر مُصرّح JWT يشير إلى مزوّد الهوية، ثم يمرّر هدف الاستدلال بموصّل bedrock-mantle الطلب إلى Bedrock موقّعاً بدور البوابة. وتخدم Anthropic Messages API، فيُضبط Claude Code كنقطة متوافقة مع Anthropic.
5. العينة في agentcore-samples: setup.py ينشئ مجمع Cognito ونطاق bedrock-gateway/invoke وعميلاً بمنح client_credentials والبوابة وهدف mantle، وverify.py يتحقق من التخزين المؤقت والتفكير الموسّع وإدخال الصور والأدوات، وdeploy.py يبني صورة ARM64 على ECR وينشئ runtime.
6. إعدادات Claude Code ثلاثة: ANTHROPIC_BASE_URL، وANTHROPIC_AUTH_TOKEN يحمل الرمز، وCLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1. ويُحذّر من apiKeyHelper لأنه يرسل الاعتماد في ترويستين فترفضه البوابة. والنماذج تُعنون بمعرّف مؤهّل مثل mantle/anthropic.claude-sonnet-5.

شو تعمل، وهذه خطوات من المقال:
1. سجّل لكل فئة وكلاء عميل OAuth بمنح client_credentials ونطاق ضيق، وامنح صلاحيات Bedrock لدور البوابة وحده.
2. جرّب العينة بالترتيب: setup.py ثم verify.py ثم deploy.py.
3. نظّف الموارد بـcleanup.py لتجنّب التكاليف.

لازم تنبّه: المقال متقدم ويفترض حساب AWS وصلاحية النماذج في منطقتك، ولـIdP مؤسسي غير Cognito وجّه المُصرّح إلى رابط OpenID Connect. وصلاحيتا bedrock-mantle:ListModels وCreateInference ليستا ضمن bedrock:*، وبدون ListModels يفشل اكتشاف النماذج. والـruntime يحتاج صور linux/arm64 ويثبّت digest الصورة، فلا يكفي :latest بل update.py. وسجل CloudWatch يحتوي نص المطالبات.

المصدر: مدونة AWS للتعلم الآلي، 29 ديسمبر 2026.
https://aws.amazon.com/blogs/machine-learning/no-human-no-browser-no-problem-governed-model-access-with-amazon-bedrock-agentcore/

#الذكاء_الاصطناعي #AWS #Bedrock #أخبار_التقنية
