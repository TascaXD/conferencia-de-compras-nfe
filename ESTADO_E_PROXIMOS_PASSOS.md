# Conferência de Compras no Intersig

## Primeira versão automática

1. A pessoa seleciona o XML da NF-e e o app extrai emitente, destinatário, itens, quantidade e unidade.
2. O leitor identifica a sessão do Intersig e abre **Compra → Orçamentos/Pedidos → Pedidos**. A busca considera todas as empresas, pois um pedido pode estar na Matriz, no Corporativo, na Filial SC ou em `TODAS`.
3. Localiza os pedidos candidatos pela razão social ou fantasia. Nome parecido e valor próximo ajudam na busca. O vínculo exige CNPJ completo confirmado no ERP e evidência nos itens. Um estabelecimento com a mesma raiz fica em consulta separada com saldo pendente. Usar o **F3 / Visualizar (Matricial)** para ler o relatório de cada candidato. Nessa visualização o CNPJ pode aparecer com o rótulo **CPF**.
4. Consulta os itens pelo F7 após confirmar o CNPJ no F3. Lê a coluna Quantidade e cruza a soma com o total do pedido. Fecha a consulta sem salvar e entrega um resumo por pedido. Os detalhes ficam disponíveis para revisão. O app dá as orientações e a equipe faz os ajustes, a separação e a entrada no ERP.

**Orçamentos ficam para uma etapa futura.** A ausência de correspondência em Pedidos vira uma pendência visível. Consultar o cadastro de Produtos para localizar compras sem nome correspondente pode ser acrescentado depois da busca principal.

## O que o resumo precisa dizer

- Se parte do pedido ficou de fora da nota, mostrar **SKU e quantidade a deixar em aberto**, desde que a captura esteja completa e o vínculo e a unidade sejam confiáveis. A equipe decide se duplica o pedido para manter o saldo aberto.
- Se chegou um item sem pedido identificado, mostrar a descrição, a quantidade e o **SKU confirmado**, quando houver. Nesta versão, a tela apenas informa a falta de vínculo. Encaminhamento à compradora e consulta ou alteração de cadastro ficam para outra etapa.
- Se o pedido estiver na Matriz ou no Corporativo e a nota for para SC, indicar a filial a revisar. **Filial SC** e **TODAS** atendem o fluxo da Filial SC.
- Se a unidade diferir ou faltar, mostrar as unidades e quantidades de cada lado, por exemplo **NF-e 300 MT | Intersig 15 PCT**. Suspender o cálculo do saldo nessa linha. Conversões precisam de uma fonte explícita.
- Se o mesmo SKU estiver em dois pedidos, mostrar os candidatos e pedir confirmação quando faltar evidência para escolher. O **xPed** do XML fica informativo. Uma nota pode cobrir vários pedidos.
- Usar **Quantidade** do pedido. Quantidade faturada, separada e a separar servem ao processo físico. Preservar zeros à esquerda. Validar GTIN e distinguir código de fornecedor, SKU e referência. Semelhança de descrição ajuda a encontrar candidatos. Se a captura ou a identidade estiver pendente, suspender os saldos afetados.

## Resumo exibido no app

A interface mostra somente pedidos com pelo menos um SKU da NF-e vinculado. Cada pedido mostra as quantidades conferidas ou ações como ajustar quantidade, deixar saldo em aberto e ajustar filial. Unidade divergente ou ausente aparece com os dois valores lado a lado. Compare a quantidade da nota com a quantidade do pedido. Itens sem pedido ficam em uma seção própria com a indicação de que não foram localizados nos pedidos consultados. A tela distingue ausência de pedidos da ausência de vínculo com os itens da nota.

O teste ao vivo da NF-e 913636 exibiu apenas os dois adaptadores na seção de itens sem pedido confirmado. O pedido do switch ficou fora do resumo.

## O que foi confirmado ao vivo

| Teste | Resultado |
| --- | --- |
| Abrir Produtos e buscar SKU | **Cadastro → Produtos → Cadastro** abriu atrás de outra janela. A busca pelo SKU **3886** retornou conector Furukawa, referência **35050206**, confirmado pelos controles do ERP. |
| Abrir Compras e procurar Klint | A consulta foi executada em **Pedidos** e **Orçamentos** com outra janela em foco. Pedidos retornou zero com esse filtro. Orçamentos encontrou o **97175** no Corporativo. |
| F3 no orçamento de teste 97175 | Abriu a visualização matricial em segundo plano. O relatório mostrou CNPJ do fornecedor, filial, SKU **43463** e quantidade **15**. O CNPJ do relatório termina em **0010-90** e o da NF-e **28652** em **0009-57**. O mesmo nome trouxe um estabelecimento diferente. |
| Orçamento em Alterar | Abriu **97175** com outra janela em foco. Foi possível ler SKU **43463**, referência **17716004** e quantidade **15**. A NF-e tem a mesma referência e **300 MT**. A unidade do orçamento não foi confirmada. **Esc → Sim** na pergunta explícita de sair sem gravar fechou a edição e retornou à lista. Bloqueio entre dois usuários ainda não foi testado. |
| Intersig minimizado | O Windows ainda identificou o processo, mas a janela do menu e a tela de compras ficaram indisponíveis. Com a janela restaurada atrás do chat, as consultas voltaram a funcionar. |

Os testes ao vivo usaram comandos locais pontuais autorizados pelo Windows, direcionados aos controles do Intersig. O **Computer Use** detectou o processo elevado, mas não disponibilizou sua janela. O executor comum roda com nível de integridade diferente. Captura direta da grade com o leitor comum falhou em um teste, e a confirmação pelos controles funcionou. A primeira consulta da NF-e 28652 confirmou o bloqueio entre o leitor comum e o Intersig elevado. A instalação do leitor autorizado resolveu esse bloqueio no teste da seção abaixo.

## Vendas local, RemoteApp e Área de Trabalho Remota

- [origem_intersig.py](origem_intersig.py) procura o `VENDAS.exe` na sessão do Windows em que o Conferência de Compras está rodando. Quando o conferidor e o Vendas rodam juntos dentro de uma sessão remota, a consulta segue pelo leitor de sempre. A instalação e o fluxo completo no host remoto ainda precisam de validação.
- A janela `RAIL_WINDOW` com título `INTERSIG Vendas` identifica o RemoteApp no cliente. Nesse caso, o aviso orienta abrir o conferidor dentro da sessão que executa o Vendas. Se a pessoa pretende usar o Vendas local, pode fechar o RemoteApp e clicar em **Continuar** para reutilizar o XML. A preferência por interromper evita consultar o Vendas local por engano com as duas origens abertas.
- Uma janela do cliente clássico de Área de Trabalho Remota pode ser detectada. De fora, o aviso é condicional, pois o conteúdo da outra sessão não é visível como janelas locais. Dentro da sessão, o Vendas é encontrado pelo processo da própria sessão.
- No RemoteApp observado, a janela local não apresentou controles internos do ERP e a leitura de imagem em segundo plano pelo `PrintWindow` falhou. Para manter a consulta de F3 e F7 em segundo plano, o próximo teste é abrir o conferidor na mesma sessão do Vendas. Para usuários que só recebem programas publicados, a alternativa é publicar o conferidor no mesmo ambiente e verificar que ambos compartilham a sessão.
- A interface foi testada com o RemoteApp aberto e confirmou o aviso ao selecionar a NF-e. **Continuar** reutilizou a mesma nota.

## Onde continuar no código

- [Abrir Conferencia.cmd](<Abrir Conferencia.cmd>) é o lançador do atalho da Área de Trabalho. [conferencia.py](conferencia.py) contém a interface, a leitura da NF-e, a comparação e o relatório.
- [importar_pedidos.py](importar_pedidos.py) lê exportações TXT e JSON. A importação manual continua disponível pela linha de comando para diagnóstico e regressão. A tela aceita apenas o XML e consulta Pedidos automaticamente.
- [consultar_intersig.py](consultar_intersig.py) contém o leitor visual acionado pelo app. A consulta abre Pedidos, busca pelo primeiro termo da razão social, confirma CNPJ no F3 e lê a parte visível da ordem. A leitura só aceita uma página confirmada. Valide a ordem correspondente, o fluxo F3 com OK e uma fonte de unidade e identificadores antes de dar a consulta como concluída. [sondar_intersig_segundo_plano.py](sondar_intersig_segundo_plano.py) só tenta ler uma grade de compras já aberta.
- [verificar_conferencia.py](verificar_conferencia.py) exercita a mesma lógica da interface com dados sintéticos e um piloto ACCO opcional. A captura [pedidos-acco-piloto.json](pedidos-acco-piloto.json) serve para regressão, com o XML da NF-e **1634498** fornecido localmente. Execute `& '.\Verificar Conferencia.cmd' --xml-acco 'CAMINHO_DO_XML'` a partir da pasta do projeto.
- Separe a detecção de sessão e de telas, a navegação, a captura, a validação e as regras de conferência. O leitor de tela e as exportações devem entregar os mesmos campos com origem e indicação de completude. O motor de comparação deve continuar testável sem Intersig.

## Leitor autorizado no Windows

- O app tenta a consulta no modo normal. Se o Windows identificar que o Intersig está elevado, solicita autorização apenas para o leitor. A confirmação vale para aquela consulta. Se o Intersig estiver fechado, minimizado ou bloqueado por outro motivo, o app mostra o aviso correspondente.
- [autorizacao_leitor.py](autorizacao_leitor.py) abre o leitor pelo consentimento do Windows e troca dados por um canal local. [leitor_autorizado.py](leitor_autorizado.py) confirma o executável do ERP e recebe somente PID, chave, nome e CNPJ para consultar **Pedidos**. A leitura do XML, a comparação e o relatório rodam no app em modo normal. O OCR trabalha em memória.
- Para consultas elevadas, o leitor protegido deve corresponder à versão exigida pelo app. Instale o leitor vigente com `Instalar Leitor.ps1` no computador em que o Vendas roda. O leitor vigente (**v32**) preserva a dupla leitura das quantidades e a identificação pelo CNPJ do F3. Usuários comuns têm somente leitura e execução na pasta protegida.
- Filial destinatária e TODAS têm prioridade. Dentro de cada grupo, o leitor usa a diferença entre o total da NF-e e o total reconhecido em duas leituras da lista. A busca preserva os outros pedidos e confirma cada vínculo com os dados do fornecedor e dos itens, inclusive quando uma NF-e cobre vários pedidos.
- Depois de ler o grupo prioritário e as linhas de filial ilegível, o leitor dispensa abrir pedidos de outras filiais se todos os itens tiverem GTIN válido com correspondência única nos pedidos legíveis da filial destinatária ou em TODAS, sem conflito de SKU, referência ou variante. Se algum F7 prioritário falhar, mostre os candidatos identificados e marque a conferência incompleta, com o número do pedido ilegível e sem recomendações de ajuste. Divergências de CNPJ e unidade continuam no resumo. Linha sem GTIN válido ou nota grande demais para enviar os produtos mantém a busca completa.
- No resumo de outro estabelecimento, mostre apenas pedidos com evidência ligada a um item da NF-e. GTIN válido ou referência completa identificam o candidato. Mostre o nome fiscal e compare as unidades, mantendo a divergência de CNPJ e sem propor ajustes ao pedido. Uma linha já apresentada nesse bloco não aparece novamente como item sem pedido.
- Some as linhas fiscais do mesmo produto e unidade ao apresentar um pedido de outro estabelecimento. Para filial ilegível ou desconhecida, mostre Conferir filial e preserve as recomendações de quantidade do vínculo confirmado.
- O leitor v14 tenta o nome fantasia quando a razão social só retorna pedidos sem itens legíveis. Se faltar leitura do F7 e ainda houver itens da NF-e sem correspondência, o resumo identifica os pedidos que ficaram sem conferência. Se dois pedidos de outro estabelecimento têm o mesmo item, mostre os pedidos como alternativas com uma única quantidade fiscal. A consulta automática pelo F7 do cadastro de Produtos ainda está pendente.
- O leitor v10 foi instalado no notebook e a NF-e 76931 foi conferida ao vivo com o Vendas local. A busca confirmou o pedido 96987, indicou Matriz → Filial SC e três ajustes de 12 para 13 UND. O atalho principal da Área de Trabalho continua apontando para o projeto.
- No reteste remoto da NF-e 76931, o conferidor abriu na mesma sessão do Vendas, encontrou o pedido 96987 e confirmou o CNPJ. A primeira leitura do F7 parou na detecção das bordas. O leitor v8 aceita as divisórias cinzas da grade observada no remoto, confirma os nomes dentro das respectivas colunas e exige a soma das linhas igual ao total do pedido.
- No reteste seguinte, o Cabo Conversor Serial ficou pendente. A referência `9037` no pedido e o código `29129037` no XML são diferentes. Quando a primeira leitura da coluna Código de barras falha, o leitor v9 recorta a célula e tenta duas escalas. Só usa o resultado se as duas leituras coincidirem e o GTIN tiver dígito verificador válido. Foi testado com o print e o XML da NF-e 76931, simulando a perda de dígitos na leitura inicial.
- O leitor v10 compara cada quantidade à releitura isolada da mesma célula antes de conferir o total do pedido. Divergências interrompem a captura com linha e SKU. Códigos de barras curtos também recebem nova leitura quando diferem do SKU.
- [preparar_leitor.py](preparar_leitor.py) monta o pacote. [Instalar Leitor.ps1](<Instalar Leitor.ps1>) prepara o ZIP em modo normal e solicita consentimento para instalar a cópia verificada. Ao publicar uma atualização do leitor, use a mesma pasta versionada no instalador e na função leitor_instalado. Abra o app pelo atalho e valide a busca ao vivo após instalar.
- O teste pela interface selecionou a NF-e **28652**, autorizou o leitor e pesquisou **KLINT** em **Pedidos**. A lista retornou **0** para esse filtro. O teste também confirmou o tratamento do cancelamento da autorização. A ausência de resultado não confirma que inexiste um pedido com outro nome cadastrado.

## Retomada e teste com pedido real

- **Continuar** mantém a NF-e validada na memória. Depois de corrigir o estado do Intersig ou cancelar, o botão reinicia a busca com os dados da mesma nota. **Selecionar XML** troca a nota.
- Ao iniciar com uma visualização F3 de pedido já aberta sobre a lista de Compras, o leitor identifica a classe e o título, envia Esc apenas à visualização e, se ela permanecer aberta, fecha a janela reconhecida. Confirma o retorno à lista antes da busca. Uma janela F7 já aberta gera um aviso específico de separação. Edição, avisos e outras telas bloqueantes exigem intervenção do usuário.
- Teste ao vivo com a NF-e 28652 e o F3 do pedido 97175 previamente aberto. O leitor retomou a lista sozinho, encontrou o pedido e confirmou a referência 17716004 em ambos os documentos, mantendo o saldo pendente por estabelecimento diferente.
- O app indica que está iniciando o leitor e troca o texto para **Buscando pedidos no Intersig** após confirmar a conexão. O aviso de autorização é dado pela janela do próprio Windows quando necessária.
- A NF-e **913636**, da Fagundez, chegou ao pedido **97185** pela aba Pedidos. O leitor reconheceu a janela do F3 e confirmou o CNPJ no campo **CPF** do fornecedor, mesmo com espaços introduzidos pelo OCR. O F3 identificou o fornecedor. A grade do F7 confirmou uma linha com SKU 036855, GTIN 7898544553761 e 50 UND. O pedido da Matriz contém um switch. A nota contém 20 adaptadores USB Archer T3U Mini e 2 adaptadores PCI Express Archer T2E. O app identificou os dois itens sem vínculo e suspendeu recomendações de saldo.

## Pedidos de outro estabelecimento

O F3 confirma o CNPJ completo do fornecedor. Se a raiz for a mesma e o estabelecimento for diferente, o leitor abre o F7 para consultar os itens. O resumo identifica a diferença de estabelecimento, mostra referências e quantidades comparáveis e mantém o saldo desse pedido pendente. Pedidos de outra raiz ficam fora da consulta ao F7. Produtos de outro estabelecimento ficam fora do cálculo de saldo de pedidos com CNPJ exato.

No teste ao vivo da NF-e 28743, o app identificou o pedido 97175, o estabelecimento da Klint terminado em 0010-90 e a NF-e em 0009-57. O F7 confirmou o SKU 043463, referência 17716004 e 15 UND. A NF-e tem referência 28050002 e 180 MT. O resumo indicou produto divergente e saldo pendente. A descrição do F7 pode vir abreviada ou com ruídos de OCR.

## Pendências em ordem de trabalho

1. **Teste principal.** Usar uma NF-e com ao menos um pedido real aprovado correspondente. Localizar o número em **Pedidos**, confirmar CNPJ e filial por F3 e ler o conjunto completo de itens, inclusive quando houver mais de uma página. O piloto ACCO verifica o motor offline. O orçamento Klint verifica a navegação e a detecção de divergências. A consulta de uma compra correspondente do início ao fim ainda não foi demonstrada.
2. **Detalhes de Pedidos.** O F3 confirma o fornecedor e o F7 lê a grade de itens. O teste da Fagundez cobriu uma linha. Valide pedidos com várias linhas, unidades infrequentes, paginação e layouts diferentes. A confirmação de SKU e quantidade usa a sequência visível e a soma do pedido. O F7 é consultado sem bipar série, selecionar setor, separar itens ou gravar.
3. **Integração.** A autorização do leitor já funciona pelo botão **Selecionar XML**. O fluxo ao vivo já confirmou a divergência da Fagundez. Ainda falta uma NF-e com itens que correspondam a um pedido aprovado, para validar vínculo, quantidades e filial de ponta a ponta.
4. **Avisos da sessão.** [sessao_intersig.py](sessao_intersig.py) separa o diagnóstico da leitura dos pedidos. A consulta distingue sessão fechada, janela minimizada, login reconhecido, aviso bloqueante, tela desconhecida e diferença de privilégios. O bloqueio foi confirmado ao vivo, com o menu visível e restaurado, o Intersig em integridade alta e o leitor em integridade média. O login ainda requer validação no ERP.
5. **Melhorias para depois.** Orçamentos como busca complementar com status próprio, busca pelo cadastro quando o nome do fornecedor divergir, leitura com outras resoluções e DPI, OCR incompleto, paginação e teste de bloqueio entre usuários. Na leitura de itens, aceitar códigos internos curtos e campo de referência em branco. Tratar exportações do pedido como fonte de apoio e manter a revisão explícita de identidade e unidade.

A operação física segue no ERP. A equipe ajusta pedidos pelo fluxo de estorno para Orçamentos e aprovação via F9, separa via F7, confere séries e usa o setor **469 – ENTRADAS SC** quando aplicável. O app termina no relatório de conferência.


## Última verificação

- **Offline:** 153 testes passaram (1 não executado: piloto ACCO sem o XML local da NF-e **1634498**). O caso de referência piloto ACCO tem 31 itens, 30 vínculos, dois avisos de filial e saldos suspensos enquanto resta um item sem vínculo. Inclui validação nos pixels reais dos pedidos **97230** e **97193**.
- **Ao vivo:** a busca em **Pedidos → TODAS → Razão Social → ACCO** preservou o foco e mostrou **0 resultados** nas duas leituras. Nenhum dos quatro pedidos históricos do piloto apareceu na grade com esse filtro. A causa não foi estabelecida. Use outra NF-e com pedido aprovado e visível na lista para validar a etapa ao vivo de ponta a ponta.


## Histórico local com Git

A raiz do repositório é a pasta do app. Registre um commit após validar cada etapa. Use `git log --oneline` para localizar versões e `git revert COMMIT` para desfazer uma alteração já registrada, mantendo o histórico. Notas fiscais e capturas de pedidos ficam fora do Git. A captura local do piloto ACCO continua disponível nesta instalação. A versão do leitor em Arquivos de Programas é instalada separadamente. Para voltar uma alteração no leitor, verifique se a pasta indicada por `leitor_instalado` corresponde à versão de destino.

## Atualização na sessão remota

- A pasta `C:\Users\Master\Documents\Codex\ConferenciaCompras-Atualizacoes` contém os arquivos de inicialização e as versões publicadas. Na sessão remota, copie uma vez `Atualizar e Abrir.cmd` e `atualizar_conferencia.py` pelo disco **C em DESKTOP-AU768BF** para a pasta local do conferidor que já contém `python` e `conferencia.py`. A partir dessa cópia local, abra `Atualizar e Abrir.cmd`. É preciso manter o redirecionamento do disco para buscar novas versões.
- O hook local `post-commit.exe` executa `publicar_conferencia.py` após cada commit desta cópia do repositório. O acionador Windows e seu código estão em `.git/hooks`. O publicador monta o pacote com os arquivos do commit e o Python e Pillow do ZIP portátil base `Conferencia-de-Compras-cf42484.zip`, ao lado do projeto. Mantenha esse ZIP para as próximas publicações. Se precisar republicar manualmente, rode `python publicar_conferencia.py` na pasta do projeto, usando o Python instalado.
- A publicação roda a verificação offline antes de apontar `atual.txt` para o pacote da nova versão. O lançador copia e extrai o pacote em `%LOCALAPPDATA%\ConferenciaCompras\versoes` antes de abrir o Python pelo disco local da sessão. Se a atualização falhar, a última versão local ou a cópia inicial continua disponível. O programa em uso permanece na pasta da versão anterior.
- O atualizador confere os arquivos do manifesto e reinstala uma cópia danificada a partir do pacote publicado. Em uma instalação que já usa o atualizador antigo, substitua `atualizar_conferencia.py` uma vez na pasta que contém `Atualizar e Abrir.cmd` para ativar esse reparo.
- O modo normal usa o leitor da versão publicada. Mudanças no leitor protegido de Arquivos de Programas exigem instalação pelo administrador autorizado no host em que o Vendas exige elevação.

## Proteções de identificação de produtos

- Descrição, código fiscal do fornecedor e referência do pedido são considerados conforme a origem. Modelo citado como aplicação aponta para candidato. Divergências de tipo, sufixo de modelo ou especificação explícita podem exigir revisão antes do cálculo de saldo. Para a fonte FT0012GT, a associação validada no fornecedor mantém o aviso de GT.
- Pedidos de outro estabelecimento usam as mesmas verificações de conflito. Quando o mesmo item tem dois SKUs candidatos no pedido, o resumo informa os candidatos uma vez e mantém o aviso de CNPJ. Linhas equivalentes do mesmo SKU continuam agrupadas.
- A publicação executa a suíte da cópia portátil e valida os arquivos do manifesto antes de trocar o ponteiro de atualização. O pacote anterior fica disponível por versão. Para rollback, preserve a pasta e o ZIP da versão anterior e aponte o canal para o identificador de 12 caracteres já verificado.
- Esta rodada verifica a interface e as regras por testes locais e portáteis. A leitura do F3/F7 com a nova versão ainda depende de validação em uma sessão aberta do Vendas.

### Segunda auditoria de identificação e atualização

- identidade_produto.py é compartilhado pelo motor de conferência e pela parada antecipada do leitor. Modelos de aplicação, variantes, numeração e especificações conflitantes pedem revisão. RAM e armazenamento são comparados pelos rótulos quando presentes. A associação de fornecedor validada para a fonte FT0012GT permanece com aviso.
- O leitor protegido desta versão exige **v32** (atualizado a partir da v31). Use `Instalar Leitor.ps1` no host do Vendas elevado. A atualização do app portátil e a instalação do leitor protegido são etapas distintas.
- A publicação verifica os arquivos SHA-256 do ZIP antes de trocar a versão ativa. A estrutura do manifesto de tamanhos continua legível pelos lançadores antigos. Para validar SHA-256 também na instalação e no cache, use o atualizador novo. Versões anteriores com manifesto continuam disponíveis para retorno. A exceção sem manifesto se restringe à cópia inicial anterior à interface atual.

### Auditorias da versão d00201a

- Leitor protegido v20. A busca recebe a unidade do XML quando há dados para parada antecipada. O leitor compartilha as regras de tensão de entrada e saída, fibras, modelo, capacidade e embalagem.
- CX/10 indica embalagem. Conflitos de fator exigem revisão. Pedidos relacionados preservam os candidatos de CNPJ exato e as linhas pendentes do XML mesmo com falha no F7.
- A recuperação do cache e a republicação tratam falhas internas de descompressão. A validação SHA-256 na sessão remota depende do atualizador efetivamente usado naquela sessão.

### Quinta auditoria

Leitor protegido v21. A conferência usa o tipo de embalagem e o fator declarado, compara variantes entre linhas fiscais do mesmo SKU antes de somar e confere saída elétrica, cor e conexão. A regressão de embalagens combina oito grafias por lado, dois fatores, duas quantidades e presença ou ausência de código de barras. O resumo de produto divergente mostra os dois documentos.

### Sexta auditoria

Leitor v22. A matriz de embalagens cobre 1.152 combinações. A comparação entre itens da NF-e usa representantes de descrições repetidas, considera variantes mesmo entre caixas e avulsos e preserva todas as linhas na soma. Cor e conexão após PARA podem exigir revisão. Medidas de velocidade, potência aparente e contagens ficam fora dos modelos.

### Distribuição para as três empresas

O destinatário da NF-e determina MATRIZ, CORPORATIVO ou FILIAL SC pelo CNPJ completo. XML de destinatário desconhecido fica pendente sem consulta pelo botão principal. O leitor v23 (atualizado para **v32** nesta rodada) tenta selecionar TODAS antes da pesquisa, confirma a grade e restringe o processo protegido à sessão do Windows. O caminho aceito pelo leitor protegido é detectado automaticamente na sessão (local ou TS).

O ZIP inclui o LEIA-ME para a equipe e abre diretamente pelo lançador local. O atualizador aceita origem_atualizacao.txt ao lado do lançador, com caminho absoluto para a pasta de publicação autorizada, e mantém o cache de cada origem no perfil do Windows. A instalação do notebook mantém sua origem anterior. A pasta autorizada da Matriz e o teste ao vivo no TS seguem pendentes.

### Auditoria QA e ajustes (v24)

- `Instalar Leitor.ps1` e `preparar_leitor.py` comparam os hashes SHA-256 do destino com o pacote antes de informar que a versão já está instalada (retornando erro explícito se houver diferença) e limpam pastas temporárias de instalação em caso de falha.
- `autorizacao_leitor.py` (`VERSAO_LEITOR = 24`) e `Instalar Leitor.ps1` permanecem sincronizados por teste automático.
- `conferencia.py` e `consultar_intersig.py` registram os filtros usados e exibem ressalva explícita quando nenhum pedido aparece na busca.
- `read_invoice` lê `protNFe/infProt/cStat`, `xMotivo` e `ide/finNFe`, exibindo avisos fiscais não bloqueantes quando `cStat` ≠ 100, `finNFe` ≠ 1 ou falta protocolo no XML.
- `leitor_autorizado.py` separa as mensagens de diagnóstico para sessão diferente, caminho do executável diferente de `C:\Intersig\VENDAS.exe` (exibindo o caminho encontrado) e dados inválidos da NF-e.
- `autorizacao_leitor.py` instala ou atualiza o leitor protegido automaticamente via `Instalar Leitor.ps1` quando detecta leitor ausente ou desatualizado, solicitando apenas a confirmação de UAC do Windows.

### Auditoria QA NF-e 19111 e ajustes (v25)

- `conferencia.py` (`read_invoice` / `reader_request`) lê `emit/xFant` do XML e envia `fantasy` ao leitor (validado em `leitor_autorizado.py`).
- `consultar_intersig.py` (`search_terms`, `search_plan`, `query_invoice`) busca por Razão Social (`xNome`) e Fantasia (`xFant`, com fallback para `xNome`), tentando 1ª e 2ª palavras não genéricas e ignorando termos genéricos (`COMERCIO`, `DISTRIBUIDORA`, `INDUSTRIA`, `LTDA`, `EIRELI`, `S/A`, `DE`, `DO`, `DA`, etc.), mantendo a confirmação do CNPJ completo no F3.
- Mensagens de falha parcial no `query_invoice` exibem o modo real que falhou em vez de texto fixo.
- `summary_report` e `failure_report` exibem apenas o título da NF-e e `"Nenhum pedido encontrado para este fornecedor."` na tela, registrando filtros usados, ressalva e dica do F7 no log de diagnóstico (`%LOCALAPPDATA%\ConferenciaCompras\diagnostico.log`).
- Leitor protegido atualizado para **v25** (`autorizacao_leitor.py` e `Instalar Leitor.ps1`).

### Auditoria Codex NF-e 2632380 e robustez F7 (v26)

- `consultar_intersig.py`: `read_cells` passa a usar escala de cinza com normalização de fundo (eliminando afinamento de ClearType em fundo amarelo); `confirm_sku_cell` exige confirmação independente e concordância entre múltiplas leituras; `confirm_row_index` recupera sequência vazia ou corrompida (ex.: `oos` → `005`) com confirmação visual; `recover_text_cell` limpa descrições e referências com ruído; `capture_stable_grid` aguarda estabilização antes da leitura.
- `consultar_intersig.py` (`search_covers_invoice`, `query_invoice`): corrige parada prematura em pedido relacionado ou irrelevante e faz deduplicação segura sem sobrescrever leitura válida com falha parcial.
- `conferencia.py` e `identidade_produto.py`: permite vínculo seguro por modelo próprio exato quando o código de barras no F7 é o próprio SKU (sem GTIN cadastrado), e reforça detecção de conflitos em modelos (`B`/`S`, `5`/`S`, `0`/`O`), polegadas de tela, comprimento de cabos, cores (`magenta`/`magenta claro`, `preto`/`colorido`), versões `XL` e embalagens.
- `diagnostico.py` e `interface_compras.py`: diagnóstico estruturado com rotação (`512 KB`, 3 backups) em `%LOCALAPPDATA%\ConferenciaCompras\diagnostico.log`, captura opcional de recortes via `CONFERENCIA_DIAGNOSTICO_RECORTES=1` e botão discreto **Diagnóstico** na interface.
- Leitor protegido atualizado para **v27** (`autorizacao_leitor.py`, `Instalar Leitor.ps1`, `diagnostico.py` e `preparar_leitor.py`), incluindo recuperação com âncora neutra para unidades curtas (`UN`, `PC`, `MT`, etc.) em `consultar_intersig.py` (`recover_unit_cell`) e barra de progresso determinada (0–100%) na instalação/atualização do leitor.

### Auditoria QA NF-e 19111 (sem GTIN) e correções relacionadas (v28)

- `conferencia.py` (`evaluate_with_differences`, `related_products`): passa a vincular NF-es sem GTIN também por `description_models` e por homógrafos estritos `0↔O` e `I↔1` em modelos longos (`>= 8` caracteres, mantendo bloqueio para modelos curtos e diferenças reais); `reader_request` envia `products` mesmo quando há itens sem GTIN.
- `identidade_produto.py`: filtra especificações técnicas (`IR30M`, `1080P`, `6500K`, `2000LM`) fora de `model_tokens`, ignora bitolas (`3X2,5MM`) em `cable_lengths` quando há comprimento em metros/cm, e avalia cor/conexão antes de `PARA`/`COMPATIVEL COM` com fallback seguro.
- `consultar_intersig.py`: `search_covers_invoice` exige cobertura real dos `products` (sem `return True` cego); `priority_orders_cover_invoice` suporta homógrafos estritos; `recover_text_cell` relê descrições com tokens suspeitos (`O`/`1`).
- `atualizar_conferencia.py`: inclui `diagnostico.py` em `ARQUIVOS_MINIMOS`.
- Leitor protegido atualizado para **v28** (`autorizacao_leitor.py`, `Instalar Leitor.ps1` e `diagnostico.py`).

### Coerência `Conferir modelo` × `Tudo certo.` (v29)

- `identidade_produto.py` (`model_warnings`): suprime `Conferir modelo` na tela quando modelos longos (`>= 8` caracteres) diferirem apenas por homógrafos estritos `0↔O` e/ou `I↔1` (registrando apenas em `diagnostico.log`), mantendo `Conferir modelo` para diferenças reais.
- `conferencia.py` (`summary_report`): exibe `Quantidades conferem.` em vez de `Tudo certo.` sempre que o pedido tiver qualquer `model_warnings` emitido.
- Leitor protegido atualizado para **v29** (`autorizacao_leitor.py`, `Instalar Leitor.ps1` e `diagnostico.py`).

### Blindagem pós-auditoria de 10.886 SKUs, TS e 3 empresas (v30)

- `identidade_produto.py` e `importar_pedidos.py`: filtragem de especificações (`WIN11`, `IR-30M`, `LGA1700`, `AM5`, dimensões, `MT/S`, `RPM`, `DPI`, `80PLUS`, `H.265+`, `AX/AC/BE`, tensões compostas) em `SPECIFICATION_TOKEN`; bloqueio de vínculo só por CPU/chipset em computadores/placas-mãe; detecção de modelos declarados disjuntos e divergência de CPU (`I3` vs `I9`); normalização de cores PT/EN; expansão de `PRODUCT_TYPE` (`CARTUCHO DE TONER`, `SSD`/`HD`/`HDD`, `CAMERA`/`DVR`/`NVR`, etc.); especificações adicionais (VA/KVA, lente, DDR, CAT, M.2, plataforma); correções de `75 HZ`, `BIVOLT`/`110/220V` vs `100-240V`, `1TB` vs `1024GB`, `PARA <categoria genérica>`, compactação sem separadores (`EPS 302` ↔ `EPS-302`) e part-numbers hifenizados (`939-001656`).
- `conferencia.py` e `canal_leitor.py`: bloqueio imediato de transferência interna entre filiais da Syma, payload via arquivo temporário e `limite_solicitacao = 65536`.
- `consultar_intersig.py`, `origem_intersig.py`, `leitor_autorizado.py`, `atualizar_conferencia.py` e `publicar_conferencia.py`: cache entre tentativas de `search_plan`, confirmação Win32 de `Pedidos`/`TODAS` e parsing resiliente de filial, detecção automática do executável do Vendas no local e TS sem caminho fixo, e inicialização remota via cache local (`%LOCALAPPDATA%\ConferenciaCompras`).
- `diagnostico.py` e `verificar_conferencia.py`: isolamento do diretório de diagnóstico durante os testes (`CONFERENCIA_PASTA_DIAGNOSTICO`) e versão sincronizada para **v30**.

### Blindagem sobre o catálogo real de 10.886 SKUs (v31)

- `identidade_produto.py`: bloqueio de chips de GPU (`RTX`/`GTX`/`RX`/`GT`), metros decimais (`0.65M`), `CAT5E/CAT6`, `18TB/45TB`, `NBR`/`RS-232`/`RS-485` e CPUs móveis (`N4500`, `XEON`, Ryzen `5625U`/`7735HS`); remoção de falsos conflitos de cor em selos `80 PLUS` e linhas `WD`; tolerância de truncamento de ~60 caracteres e dispensa de `disjoint_declared` quando `same_barcode=True`; `PRODUCT_TYPE` incompatível por padrão fora de `synonyms` (incluindo `REFIL`/`TINTA`); bloqueio de part-numbers finais divergentes (`EDA52`, `VHD 3220`) quando `same_barcode=False`; `voltages_match` aceitando `unknown` vs `in`/`out` e `screen_inches` com decimais (`21,5"`, `23,8"`).
- `origem_intersig.py`: fallback `pids_por_janela_intersig` aceitando `TApplication` mesmo invisível no TS.
- Versão sincronizada para **v31** (`autorizacao_leitor.py`, `Instalar Leitor.ps1` e `diagnostico.py`).

### Ajustes pós-auditoria de 16 XMLs reais e catálogo (v32)

- `identidade_produto.py`: corrige `wifi_pattern` em `product_conflicts` quando a variante (`MINI`/`PRO`, etc.) aparece como palavra isolada no outro texto (ex.: `T3U MINI AC1300` vs `T3U AC1300 mini`); filtra `AWG`, `G-652D`/`G-657A` e GPUs `\d{4}XTX?` em `SPECIFICATION_TOKEN`; remove falso conflito de cor em `WESTERN DIGITAL` + `GOLD`/`BLUE`/etc.; amplia `screen_inches` para aspas tipográficas e decimais conhecidos sem aspas (`23,8 DELL`, `21,5”`).
- `conferencia.py`: `read_invoice` rejeita XML de CT-e (`cteProc`/`CTe`/`infCte`) antes de ler `infNFe` e evita `<infDoc>/<infNFe>`; `unit_key` normaliza `PÇ`/`UNIDADE` para `UN` e `M`/`MT`/`MTS`/`METRO`/`METROS` para `MT`.
- `consultar_intersig.py`: adiciona `BRASIL` em `GENERIC_SUPPLIER_WORDS` e prioriza palavras com `len >= 3` antes de siglas de 2 letras em `search_terms` (`SHARA` antes de `TS`).
- Versão sincronizada para **v32** (`autorizacao_leitor.py`, `Instalar Leitor.ps1` e `diagnostico.py`).
