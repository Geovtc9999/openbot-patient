-- Normalisation française des chats sur la base `care` (casibase de openagent-care uniquement)
-- Contourne le code Go en dur d'OpenAgent 2.95.1 :
--   if store.Welcome != "Hello" { chat.DisplayName = "新会话"; chat.Category = "默认分类" }
-- Le trigger est stocké dans le volume MySQL (persistant aux redémarrages de conteneur).

UPDATE chat SET category = 'Catégorie par défaut' WHERE category IN ('Default Category', '默认分类');
UPDATE chat SET display_name = 'Nouvelle conversation' WHERE display_name IN ('New Chat', '新会话');

DROP TRIGGER IF EXISTS chat_category_fr;
delimiter $$
CREATE TRIGGER chat_category_fr BEFORE INSERT ON chat FOR EACH ROW BEGIN
  SET NEW.category = IF(NEW.category IN ('Default Category', '默认分类'), 'Catégorie par défaut', NEW.category);
  SET NEW.display_name = IF(NEW.display_name IN ('New Chat', '新会话'), 'Nouvelle conversation', NEW.display_name);
END$$
delimiter ;
