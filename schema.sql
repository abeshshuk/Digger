-- Empty Digger database (same layout as Discogs Player's)
CREATE TABLE albums (
              discogs_release_id TEXT PRIMARY KEY,
              artist TEXT NOT NULL,
              title TEXT NOT NULL,
              label TEXT,
              catalog_number TEXT,
              format TEXT,
              country TEXT,
              released_year INTEGER,
              cover_image_url TEXT,
              resource_url TEXT,
              price_low REAL,
              price_median REAL,
              price_high REAL,
              created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
              updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            , have_count INTEGER DEFAULT 0, want_count INTEGER DEFAULT 0, avg_rating REAL DEFAULT 0, ratings_count INTEGER DEFAULT 0, last_sold_date TEXT, num_for_sale INTEGER, enriched_at DATETIME);
CREATE TABLE tracks (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              album_id TEXT NOT NULL,
              position TEXT NOT NULL,
              title TEXT NOT NULL,
              duration TEXT,
              side TEXT,
              FOREIGN KEY (album_id) REFERENCES albums(discogs_release_id) ON DELETE CASCADE
            );
CREATE TABLE genres (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              name TEXT UNIQUE NOT NULL
            );
CREATE TABLE album_genres (
              album_id TEXT NOT NULL,
              genre_id INTEGER NOT NULL,
              PRIMARY KEY (album_id, genre_id),
              FOREIGN KEY (album_id) REFERENCES albums(discogs_release_id) ON DELETE CASCADE,
              FOREIGN KEY (genre_id) REFERENCES genres(id) ON DELETE CASCADE
            );
CREATE TABLE styles (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              name TEXT UNIQUE NOT NULL
            );
CREATE TABLE album_styles (
              album_id TEXT NOT NULL,
              style_id INTEGER NOT NULL,
              PRIMARY KEY (album_id, style_id),
              FOREIGN KEY (album_id) REFERENCES albums(discogs_release_id) ON DELETE CASCADE,
              FOREIGN KEY (style_id) REFERENCES styles(id) ON DELETE CASCADE
            );
CREATE TABLE youtube_videos (
              id TEXT PRIMARY KEY,
              title TEXT,
              url TEXT
            );
CREATE TABLE album_videos (
              album_id TEXT NOT NULL,
              video_id TEXT NOT NULL,
              order_index INTEGER DEFAULT 0,
              PRIMARY KEY (album_id, video_id),
              FOREIGN KEY (album_id) REFERENCES albums(discogs_release_id) ON DELETE CASCADE,
              FOREIGN KEY (video_id) REFERENCES youtube_videos(id) ON DELETE CASCADE
            );
CREATE TABLE sellers (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              name TEXT NOT NULL,
              slug TEXT UNIQUE,
              ships_from TEXT,
              rating REAL,
              rating_count INTEGER,
              uri TEXT
            , discogs_seller_id INTEGER);
CREATE TABLE collection_items (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              album_id TEXT NOT NULL,
              seller_id INTEGER,
              collection_id INTEGER,
              price REAL,
              currency TEXT,
              condition TEXT,
              sleeve_condition TEXT,
              notes TEXT,
              is_available BOOLEAN,
              is_new INTEGER DEFAULT 0,
              item_url TEXT,
              FOREIGN KEY (album_id) REFERENCES albums(discogs_release_id) ON DELETE CASCADE,
              FOREIGN KEY (seller_id) REFERENCES sellers(id) ON DELETE SET NULL
            );
CREATE TABLE playlists (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              title TEXT NOT NULL,
              description TEXT,
              is_system BOOLEAN DEFAULT 0,
              created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
CREATE TABLE playlist_items (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              playlist_id INTEGER NOT NULL,
              video_id TEXT NOT NULL,
              position INTEGER NOT NULL,
              added_at DATETIME DEFAULT CURRENT_TIMESTAMP, hidden INTEGER NOT NULL DEFAULT 0, rating INTEGER NOT NULL DEFAULT 0,
              FOREIGN KEY (playlist_id) REFERENCES playlists(id) ON DELETE CASCADE,
              FOREIGN KEY (video_id) REFERENCES youtube_videos(id) ON DELETE CASCADE
            );
CREATE TABLE user_interactions (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              album_id TEXT NOT NULL,
              interaction_type TEXT NOT NULL,
              video_id TEXT,
              created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
              FOREIGN KEY (album_id) REFERENCES albums(discogs_release_id) ON DELETE CASCADE,
              FOREIGN KEY (video_id) REFERENCES youtube_videos(id) ON DELETE SET NULL
            );
CREATE TABLE settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
          );
CREATE TABLE scrape_jobs (
            id TEXT PRIMARY KEY,
            seller TEXT NOT NULL,
            status TEXT NOT NULL,
            albums_added INTEGER DEFAULT 0,
            albums_updated INTEGER DEFAULT 0,
            total_items INTEGER DEFAULT 0,
            error_message TEXT,
            started_at DATETIME NOT NULL,
            completed_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
          , logs TEXT DEFAULT '[]', url TEXT);
CREATE TABLE user_collection (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            discogs_release_id TEXT NOT NULL,
            type TEXT NOT NULL CHECK(type IN ('collection', 'wantlist')),
            -- Collection-specific fields
            folder_id INTEGER DEFAULT 1,     -- Discogs folder ID (1 = Uncategorized)
            instance_id INTEGER,             -- Required for deletion from collection
            rating INTEGER DEFAULT 0,        -- User's rating (0-5, 0 = unrated)
            notes TEXT,                      -- User's notes
            -- Timestamps
            date_added TEXT,                 -- When added on Discogs
            synced_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            -- Constraints
            UNIQUE(discogs_release_id, type)
          );
CREATE TABLE cart_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            album_id TEXT NOT NULL,
            collection_item_id INTEGER NOT NULL,
            added_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(collection_item_id),
            FOREIGN KEY (album_id) REFERENCES albums(discogs_release_id) ON DELETE CASCADE,
            FOREIGN KEY (collection_item_id) REFERENCES collection_items(id) ON DELETE CASCADE
          );
CREATE INDEX idx_tracks_album_id ON tracks(album_id);
CREATE INDEX idx_album_videos_album_id ON album_videos(album_id);
CREATE INDEX idx_album_videos_video_id ON album_videos(video_id);
CREATE INDEX idx_collection_items_album_id ON collection_items(album_id);
CREATE INDEX idx_collection_items_seller_id ON collection_items(seller_id);
CREATE INDEX idx_playlist_items_playlist_id ON playlist_items(playlist_id);
CREATE INDEX idx_user_interactions_album_id ON user_interactions(album_id);
CREATE INDEX idx_user_interactions_type ON user_interactions(interaction_type);
CREATE INDEX idx_albums_artist ON albums(artist);
CREATE INDEX idx_albums_released_year ON albums(released_year);
CREATE UNIQUE INDEX idx_sellers_discogs_id ON sellers(discogs_seller_id);
CREATE INDEX idx_scrape_jobs_started_at ON scrape_jobs(started_at DESC);
CREATE INDEX idx_user_collection_type ON user_collection(type);
CREATE INDEX idx_user_collection_release ON user_collection(discogs_release_id);
CREATE INDEX idx_cart_items_album_id ON cart_items(album_id);
CREATE UNIQUE INDEX idx_collection_items_item_url ON collection_items(item_url) WHERE item_url IS NOT NULL AND item_url != '';
CREATE TRIGGER update_albums_timestamp 
            AFTER UPDATE ON albums
            FOR EACH ROW
            BEGIN
              UPDATE albums SET updated_at = CURRENT_TIMESTAMP WHERE discogs_release_id = NEW.discogs_release_id;
            END;
INSERT INTO styles (name) VALUES ('AOR');
INSERT INTO styles (name) VALUES ('Aboriginal');
INSERT INTO styles (name) VALUES ('Abstract');
INSERT INTO styles (name) VALUES ('Acid');
INSERT INTO styles (name) VALUES ('Acid House');
INSERT INTO styles (name) VALUES ('Acid Jazz');
INSERT INTO styles (name) VALUES ('Acid Rock');
INSERT INTO styles (name) VALUES ('Acoustic');
INSERT INTO styles (name) VALUES ('African');
INSERT INTO styles (name) VALUES ('Afro-Cuban');
INSERT INTO styles (name) VALUES ('Afro-Cuban Jazz');
INSERT INTO styles (name) VALUES ('Afrobeat');
INSERT INTO styles (name) VALUES ('Alt-Pop');
INSERT INTO styles (name) VALUES ('Alternative Metal');
INSERT INTO styles (name) VALUES ('Alternative Rock');
INSERT INTO styles (name) VALUES ('Amapiano');
INSERT INTO styles (name) VALUES ('Ambient');
INSERT INTO styles (name) VALUES ('Ambient House');
INSERT INTO styles (name) VALUES ('Anarcho-Punk');
INSERT INTO styles (name) VALUES ('Andean Music');
INSERT INTO styles (name) VALUES ('Anison');
INSERT INTO styles (name) VALUES ('Appalachian Music');
INSERT INTO styles (name) VALUES ('Arena Rock');
INSERT INTO styles (name) VALUES ('Art Rock');
INSERT INTO styles (name) VALUES ('Atmospheric Black Metal');
INSERT INTO styles (name) VALUES ('Audiobook');
INSERT INTO styles (name) VALUES ('Avant-garde Jazz');
INSERT INTO styles (name) VALUES ('Avantgarde');
INSERT INTO styles (name) VALUES ('Balearic');
INSERT INTO styles (name) VALUES ('Ballad');
INSERT INTO styles (name) VALUES ('Ballet');
INSERT INTO styles (name) VALUES ('Ballroom');
INSERT INTO styles (name) VALUES ('Baltimore Club');
INSERT INTO styles (name) VALUES ('Banda');
INSERT INTO styles (name) VALUES ('Baroque');
INSERT INTO styles (name) VALUES ('Baroque Pop');
INSERT INTO styles (name) VALUES ('Bass Music');
INSERT INTO styles (name) VALUES ('Bassline');
INSERT INTO styles (name) VALUES ('Batucada');
INSERT INTO styles (name) VALUES ('Bayou Funk');
INSERT INTO styles (name) VALUES ('Beat');
INSERT INTO styles (name) VALUES ('Beatbox');
INSERT INTO styles (name) VALUES ('Beatdown');
INSERT INTO styles (name) VALUES ('Beguine');
INSERT INTO styles (name) VALUES ('Berlin-School');
INSERT INTO styles (name) VALUES ('Bhangra');
INSERT INTO styles (name) VALUES ('Big Band');
INSERT INTO styles (name) VALUES ('Big Beat');
INSERT INTO styles (name) VALUES ('Black Metal');
INSERT INTO styles (name) VALUES ('Blackgaze');
INSERT INTO styles (name) VALUES ('Bleep');
INSERT INTO styles (name) VALUES ('Bluegrass');
INSERT INTO styles (name) VALUES ('Blues Rock');
INSERT INTO styles (name) VALUES ('Bolero');
INSERT INTO styles (name) VALUES ('Boogaloo');
INSERT INTO styles (name) VALUES ('Boogie');
INSERT INTO styles (name) VALUES ('Boogie Woogie');
INSERT INTO styles (name) VALUES ('Boom Bap');
INSERT INTO styles (name) VALUES ('Bop');
INSERT INTO styles (name) VALUES ('Bossa Nova');
INSERT INTO styles (name) VALUES ('Bossanova');
INSERT INTO styles (name) VALUES ('Bounce');
INSERT INTO styles (name) VALUES ('Brass Band');
INSERT INTO styles (name) VALUES ('Breakbeat');
INSERT INTO styles (name) VALUES ('Breakcore');
INSERT INTO styles (name) VALUES ('Breaks');
INSERT INTO styles (name) VALUES ('Britcore');
INSERT INTO styles (name) VALUES ('Britpop');
INSERT INTO styles (name) VALUES ('Broken Beat');
INSERT INTO styles (name) VALUES ('Brutal Death Metal');
INSERT INTO styles (name) VALUES ('Bubblegum');
INSERT INTO styles (name) VALUES ('Bubbling');
INSERT INTO styles (name) VALUES ('Cabaret');
INSERT INTO styles (name) VALUES ('Cajun');
INSERT INTO styles (name) VALUES ('Calypso');
INSERT INTO styles (name) VALUES ('Cambodian Classical');
INSERT INTO styles (name) VALUES ('Cantata');
INSERT INTO styles (name) VALUES ('Cantopop');
INSERT INTO styles (name) VALUES ('Canzone Napoletana');
INSERT INTO styles (name) VALUES ('Cape Jazz');
INSERT INTO styles (name) VALUES ('Celtic');
INSERT INTO styles (name) VALUES ('Cha-Cha');
INSERT INTO styles (name) VALUES ('Chamber Music');
INSERT INTO styles (name) VALUES ('Champeta');
INSERT INTO styles (name) VALUES ('Chanson');
INSERT INTO styles (name) VALUES ('Chicago Blues');
INSERT INTO styles (name) VALUES ('Chillwave');
INSERT INTO styles (name) VALUES ('Chiptune');
INSERT INTO styles (name) VALUES ('Choral');
INSERT INTO styles (name) VALUES ('Chutney');
INSERT INTO styles (name) VALUES ('City Pop');
INSERT INTO styles (name) VALUES ('Classic Rock');
INSERT INTO styles (name) VALUES ('Classical');
INSERT INTO styles (name) VALUES ('Cloud Rap');
INSERT INTO styles (name) VALUES ('Coldwave');
INSERT INTO styles (name) VALUES ('Comedy');
INSERT INTO styles (name) VALUES ('Comfy Synth');
INSERT INTO styles (name) VALUES ('Compas');
INSERT INTO styles (name) VALUES ('Concerto');
INSERT INTO styles (name) VALUES ('Concerto Grosso');
INSERT INTO styles (name) VALUES ('Conscious');
INSERT INTO styles (name) VALUES ('Contemporary');
INSERT INTO styles (name) VALUES ('Contemporary Jazz');
INSERT INTO styles (name) VALUES ('Contemporary R&B');
INSERT INTO styles (name) VALUES ('Cool Jazz');
INSERT INTO styles (name) VALUES ('Corrido');
INSERT INTO styles (name) VALUES ('Country');
INSERT INTO styles (name) VALUES ('Country Blues');
INSERT INTO styles (name) VALUES ('Country Rock');
INSERT INTO styles (name) VALUES ('Crossover thrash');
INSERT INTO styles (name) VALUES ('Crunk');
INSERT INTO styles (name) VALUES ('Crust');
INSERT INTO styles (name) VALUES ('Cumbia');
INSERT INTO styles (name) VALUES ('Cut-up/DJ');
INSERT INTO styles (name) VALUES ('DJ Battle Tool');
INSERT INTO styles (name) VALUES ('Dance-pop');
INSERT INTO styles (name) VALUES ('Dancehall');
INSERT INTO styles (name) VALUES ('Dances');
INSERT INTO styles (name) VALUES ('Dark Ambient');
INSERT INTO styles (name) VALUES ('Dark Electro');
INSERT INTO styles (name) VALUES ('Dark Jazz');
INSERT INTO styles (name) VALUES ('Darkwave');
INSERT INTO styles (name) VALUES ('Death Metal');
INSERT INTO styles (name) VALUES ('Deathcore');
INSERT INTO styles (name) VALUES ('Deathrock');
INSERT INTO styles (name) VALUES ('Deconstructed Club');
INSERT INTO styles (name) VALUES ('Deep House');
INSERT INTO styles (name) VALUES ('Deep Techno');
INSERT INTO styles (name) VALUES ('Delta Blues');
INSERT INTO styles (name) VALUES ('Descarga');
INSERT INTO styles (name) VALUES ('Dialogue');
INSERT INTO styles (name) VALUES ('Disco');
INSERT INTO styles (name) VALUES ('Disco Polo');
INSERT INTO styles (name) VALUES ('Divertimento');
INSERT INTO styles (name) VALUES ('Dixieland');
INSERT INTO styles (name) VALUES ('Donk');
INSERT INTO styles (name) VALUES ('Doo Wop');
INSERT INTO styles (name) VALUES ('Doom Metal');
INSERT INTO styles (name) VALUES ('Doomcore');
INSERT INTO styles (name) VALUES ('Downtempo');
INSERT INTO styles (name) VALUES ('Dream Pop');
INSERT INTO styles (name) VALUES ('Drill');
INSERT INTO styles (name) VALUES ('Drone');
INSERT INTO styles (name) VALUES ('Drum n Bass');
INSERT INTO styles (name) VALUES ('Dub');
INSERT INTO styles (name) VALUES ('Dub Poetry');
INSERT INTO styles (name) VALUES ('Dub Techno');
INSERT INTO styles (name) VALUES ('Dubstep');
INSERT INTO styles (name) VALUES ('Dungeon Synth');
INSERT INTO styles (name) VALUES ('EBM');
INSERT INTO styles (name) VALUES ('East Coast Blues');
INSERT INTO styles (name) VALUES ('Easy Listening');
INSERT INTO styles (name) VALUES ('Education');
INSERT INTO styles (name) VALUES ('Electric Blues');
INSERT INTO styles (name) VALUES ('Electro');
INSERT INTO styles (name) VALUES ('Electro House');
INSERT INTO styles (name) VALUES ('Electro Swing');
INSERT INTO styles (name) VALUES ('Electroacoustic');
INSERT INTO styles (name) VALUES ('Electroclash');
INSERT INTO styles (name) VALUES ('Emo');
INSERT INTO styles (name) VALUES ('Erotic');
INSERT INTO styles (name) VALUES ('Ethereal');
INSERT INTO styles (name) VALUES ('Ethno-pop');
INSERT INTO styles (name) VALUES ('Etude');
INSERT INTO styles (name) VALUES ('Euro House');
INSERT INTO styles (name) VALUES ('Euro Trance');
INSERT INTO styles (name) VALUES ('Euro-Disco');
INSERT INTO styles (name) VALUES ('Eurobeat');
INSERT INTO styles (name) VALUES ('Eurodance');
INSERT INTO styles (name) VALUES ('Europop');
INSERT INTO styles (name) VALUES ('Exotica');
INSERT INTO styles (name) VALUES ('Experimental');
INSERT INTO styles (name) VALUES ('Fado');
INSERT INTO styles (name) VALUES ('Fantasia');
INSERT INTO styles (name) VALUES ('Favela Funk');
INSERT INTO styles (name) VALUES ('Field Recording');
INSERT INTO styles (name) VALUES ('Flamenco');
INSERT INTO styles (name) VALUES ('Folk');
INSERT INTO styles (name) VALUES ('Folk Metal');
INSERT INTO styles (name) VALUES ('Folk Rock');
INSERT INTO styles (name) VALUES ('Footwork');
INSERT INTO styles (name) VALUES ('Forró');
INSERT INTO styles (name) VALUES ('Free Funk');
INSERT INTO styles (name) VALUES ('Free Improvisation');
INSERT INTO styles (name) VALUES ('Free Jazz');
INSERT INTO styles (name) VALUES ('Freestyle');
INSERT INTO styles (name) VALUES ('Freetekno');
INSERT INTO styles (name) VALUES ('French House');
INSERT INTO styles (name) VALUES ('Funeral Doom Metal');
INSERT INTO styles (name) VALUES ('Funk');
INSERT INTO styles (name) VALUES ('Funk Metal');
INSERT INTO styles (name) VALUES ('Fusion');
INSERT INTO styles (name) VALUES ('Future Bass');
INSERT INTO styles (name) VALUES ('Future House');
INSERT INTO styles (name) VALUES ('Future Jazz');
INSERT INTO styles (name) VALUES ('Future Pop');
INSERT INTO styles (name) VALUES ('G-Funk');
INSERT INTO styles (name) VALUES ('Gabber');
INSERT INTO styles (name) VALUES ('Gamelan');
INSERT INTO styles (name) VALUES ('Gangsta');
INSERT INTO styles (name) VALUES ('Garage House');
INSERT INTO styles (name) VALUES ('Garage Rock');
INSERT INTO styles (name) VALUES ('Ghetto');
INSERT INTO styles (name) VALUES ('Ghetto House');
INSERT INTO styles (name) VALUES ('Ghettotech');
INSERT INTO styles (name) VALUES ('Glam');
INSERT INTO styles (name) VALUES ('Glitch');
INSERT INTO styles (name) VALUES ('Glitch Hop');
INSERT INTO styles (name) VALUES ('Gnawa');
INSERT INTO styles (name) VALUES ('Go-Go');
INSERT INTO styles (name) VALUES ('Goa Trance');
INSERT INTO styles (name) VALUES ('Goregrind');
INSERT INTO styles (name) VALUES ('Gospel');
INSERT INTO styles (name) VALUES ('Goth Rock');
INSERT INTO styles (name) VALUES ('Gothic Metal');
INSERT INTO styles (name) VALUES ('Gqom');
INSERT INTO styles (name) VALUES ('Grime');
INSERT INTO styles (name) VALUES ('Grindcore');
INSERT INTO styles (name) VALUES ('Griot');
INSERT INTO styles (name) VALUES ('Groove Metal');
INSERT INTO styles (name) VALUES ('Grunge');
INSERT INTO styles (name) VALUES ('Guaguancó');
INSERT INTO styles (name) VALUES ('Guaracha');
INSERT INTO styles (name) VALUES ('Gwo Ka');
INSERT INTO styles (name) VALUES ('Gypsy Jazz');
INSERT INTO styles (name) VALUES ('Halftime');
INSERT INTO styles (name) VALUES ('Hands Up');
INSERT INTO styles (name) VALUES ('Happy Hardcore');
INSERT INTO styles (name) VALUES ('Hard Beat');
INSERT INTO styles (name) VALUES ('Hard Bop');
INSERT INTO styles (name) VALUES ('Hard House');
INSERT INTO styles (name) VALUES ('Hard Rock');
INSERT INTO styles (name) VALUES ('Hard Techno');
INSERT INTO styles (name) VALUES ('Hard Trance');
INSERT INTO styles (name) VALUES ('Hardcore');
INSERT INTO styles (name) VALUES ('Hardcore Hip-Hop');
INSERT INTO styles (name) VALUES ('Hardstyle');
INSERT INTO styles (name) VALUES ('Harmonica Blues');
INSERT INTO styles (name) VALUES ('Harsh Noise Wall');
INSERT INTO styles (name) VALUES ('Hawaiian');
INSERT INTO styles (name) VALUES ('Heavy Metal');
INSERT INTO styles (name) VALUES ('Hi NRG');
INSERT INTO styles (name) VALUES ('Highlife');
INSERT INTO styles (name) VALUES ('Hill Country Blues');
INSERT INTO styles (name) VALUES ('Hillbilly');
INSERT INTO styles (name) VALUES ('Hindustani');
INSERT INTO styles (name) VALUES ('Hip Hop');
INSERT INTO styles (name) VALUES ('Hip-House');
INSERT INTO styles (name) VALUES ('Hokkien Pop');
INSERT INTO styles (name) VALUES ('Holiday');
INSERT INTO styles (name) VALUES ('Honky Tonk');
INSERT INTO styles (name) VALUES ('Horror Rock');
INSERT INTO styles (name) VALUES ('Horrorcore');
INSERT INTO styles (name) VALUES ('House');
INSERT INTO styles (name) VALUES ('Hyperpop');
INSERT INTO styles (name) VALUES ('Hyphy');
INSERT INTO styles (name) VALUES ('Hypnagogic pop');
INSERT INTO styles (name) VALUES ('IDM');
INSERT INTO styles (name) VALUES ('Illbient');
INSERT INTO styles (name) VALUES ('Impressionist');
INSERT INTO styles (name) VALUES ('Indian Classical');
INSERT INTO styles (name) VALUES ('Indie Pop');
INSERT INTO styles (name) VALUES ('Indie Rock');
INSERT INTO styles (name) VALUES ('Industrial');
INSERT INTO styles (name) VALUES ('Industrial Metal');
INSERT INTO styles (name) VALUES ('Instrumental');
INSERT INTO styles (name) VALUES ('Interview');
INSERT INTO styles (name) VALUES ('Italo House');
INSERT INTO styles (name) VALUES ('Italo-Disco');
INSERT INTO styles (name) VALUES ('Italodance');
INSERT INTO styles (name) VALUES ('J-Rock');
INSERT INTO styles (name) VALUES ('J-pop');
INSERT INTO styles (name) VALUES ('Jangle Pop');
INSERT INTO styles (name) VALUES ('Jazz-Funk');
INSERT INTO styles (name) VALUES ('Jazz-Rock');
INSERT INTO styles (name) VALUES ('Jazzdance');
INSERT INTO styles (name) VALUES ('Jazzy Hip-Hop');
INSERT INTO styles (name) VALUES ('Jersey Club');
INSERT INTO styles (name) VALUES ('Juke');
INSERT INTO styles (name) VALUES ('Jump Blues');
INSERT INTO styles (name) VALUES ('Jumpstyle');
INSERT INTO styles (name) VALUES ('Jungle');
INSERT INTO styles (name) VALUES ('K-Rock');
INSERT INTO styles (name) VALUES ('K-pop');
INSERT INTO styles (name) VALUES ('Kayōkyoku');
INSERT INTO styles (name) VALUES ('Keyboard');
INSERT INTO styles (name) VALUES ('Klezmer');
INSERT INTO styles (name) VALUES ('Krautrock');
INSERT INTO styles (name) VALUES ('Kuduro');
INSERT INTO styles (name) VALUES ('Kwaito');
INSERT INTO styles (name) VALUES ('Late Romantic');
INSERT INTO styles (name) VALUES ('Latin');
INSERT INTO styles (name) VALUES ('Latin Jazz');
INSERT INTO styles (name) VALUES ('Latin Pop');
INSERT INTO styles (name) VALUES ('Laïkó');
INSERT INTO styles (name) VALUES ('Leftfield');
INSERT INTO styles (name) VALUES ('Levenslied');
INSERT INTO styles (name) VALUES ('Light Music');
INSERT INTO styles (name) VALUES ('Lo-Fi');
INSERT INTO styles (name) VALUES ('Lounge');
INSERT INTO styles (name) VALUES ('Lovers Rock');
INSERT INTO styles (name) VALUES ('Lullaby');
INSERT INTO styles (name) VALUES ('MPB');
INSERT INTO styles (name) VALUES ('Makina');
INSERT INTO styles (name) VALUES ('Mambo');
INSERT INTO styles (name) VALUES ('Mandopop');
INSERT INTO styles (name) VALUES ('Marches');
INSERT INTO styles (name) VALUES ('Mariachi');
INSERT INTO styles (name) VALUES ('Math Rock');
INSERT INTO styles (name) VALUES ('Mathcore');
INSERT INTO styles (name) VALUES ('Mbalax');
INSERT INTO styles (name) VALUES ('Medieval');
INSERT INTO styles (name) VALUES ('Melodic Death Metal');
INSERT INTO styles (name) VALUES ('Melodic Hardcore');
INSERT INTO styles (name) VALUES ('Memphis Blues');
INSERT INTO styles (name) VALUES ('Memphis Rap');
INSERT INTO styles (name) VALUES ('Merengue');
INSERT INTO styles (name) VALUES ('Metalcore');
INSERT INTO styles (name) VALUES ('Miami Bass');
INSERT INTO styles (name) VALUES ('Microhouse');
INSERT INTO styles (name) VALUES ('Midwest Emo');
INSERT INTO styles (name) VALUES ('Military');
INSERT INTO styles (name) VALUES ('Minimal');
INSERT INTO styles (name) VALUES ('Minimal Techno');
INSERT INTO styles (name) VALUES ('Minimalism');
INSERT INTO styles (name) VALUES ('Minneapolis Sound');
INSERT INTO styles (name) VALUES ('Mod');
INSERT INTO styles (name) VALUES ('Modal');
INSERT INTO styles (name) VALUES ('Modern');
INSERT INTO styles (name) VALUES ('Modern Classical');
INSERT INTO styles (name) VALUES ('Modern Electric Blues');
INSERT INTO styles (name) VALUES ('Monolog');
INSERT INTO styles (name) VALUES ('Moombahton');
INSERT INTO styles (name) VALUES ('Mouth Music');
INSERT INTO styles (name) VALUES ('Music Hall');
INSERT INTO styles (name) VALUES ('Musical');
INSERT INTO styles (name) VALUES ('Musique Concrète');
INSERT INTO styles (name) VALUES ('NDW');
INSERT INTO styles (name) VALUES ('Neo Soul');
INSERT INTO styles (name) VALUES ('Neo Trance');
INSERT INTO styles (name) VALUES ('Neo-Classical');
INSERT INTO styles (name) VALUES ('Neo-Romantic');
INSERT INTO styles (name) VALUES ('Neofolk');
INSERT INTO styles (name) VALUES ('Neopagan');
INSERT INTO styles (name) VALUES ('New Age');
INSERT INTO styles (name) VALUES ('New Beat');
INSERT INTO styles (name) VALUES ('New Jack Swing');
INSERT INTO styles (name) VALUES ('New Wave');
INSERT INTO styles (name) VALUES ('No Wave');
INSERT INTO styles (name) VALUES ('Nocturne');
INSERT INTO styles (name) VALUES ('Noise');
INSERT INTO styles (name) VALUES ('Noise Rock');
INSERT INTO styles (name) VALUES ('Nordic');
INSERT INTO styles (name) VALUES ('Norteño');
INSERT INTO styles (name) VALUES ('Novelty');
INSERT INTO styles (name) VALUES ('Nu Metal');
INSERT INTO styles (name) VALUES ('Nu-Disco');
INSERT INTO styles (name) VALUES ('Nursery Rhymes');
INSERT INTO styles (name) VALUES ('Oi');
INSERT INTO styles (name) VALUES ('Opera');
INSERT INTO styles (name) VALUES ('Operetta');
INSERT INTO styles (name) VALUES ('Oratorio');
INSERT INTO styles (name) VALUES ('Orchestra');
INSERT INTO styles (name) VALUES ('Organ');
INSERT INTO styles (name) VALUES ('Overture');
INSERT INTO styles (name) VALUES ('P.Funk');
INSERT INTO styles (name) VALUES ('Pachanga');
INSERT INTO styles (name) VALUES ('Pacific');
INSERT INTO styles (name) VALUES ('Parody');
INSERT INTO styles (name) VALUES ('Percussion Ensemble');
INSERT INTO styles (name) VALUES ('Phonk');
INSERT INTO styles (name) VALUES ('Piano');
INSERT INTO styles (name) VALUES ('Piano Blues');
INSERT INTO styles (name) VALUES ('Piedmont Blues');
INSERT INTO styles (name) VALUES ('Pipe & Drum');
INSERT INTO styles (name) VALUES ('Plena');
INSERT INTO styles (name) VALUES ('Poetry');
INSERT INTO styles (name) VALUES ('Political');
INSERT INTO styles (name) VALUES ('Polka');
INSERT INTO styles (name) VALUES ('Pop Punk');
INSERT INTO styles (name) VALUES ('Pop Rap');
INSERT INTO styles (name) VALUES ('Pop Rock');
INSERT INTO styles (name) VALUES ('Post Bop');
INSERT INTO styles (name) VALUES ('Post Rock');
INSERT INTO styles (name) VALUES ('Post-Grunge');
INSERT INTO styles (name) VALUES ('Post-Hardcore');
INSERT INTO styles (name) VALUES ('Post-Metal');
INSERT INTO styles (name) VALUES ('Post-Modern');
INSERT INTO styles (name) VALUES ('Post-Punk');
INSERT INTO styles (name) VALUES ('Power Electronics');
INSERT INTO styles (name) VALUES ('Power Metal');
INSERT INTO styles (name) VALUES ('Power Pop');
INSERT INTO styles (name) VALUES ('Power Violence');
INSERT INTO styles (name) VALUES ('Prelude');
INSERT INTO styles (name) VALUES ('Prog Rock');
INSERT INTO styles (name) VALUES ('Program Music');
INSERT INTO styles (name) VALUES ('Progressive Breaks');
INSERT INTO styles (name) VALUES ('Progressive House');
INSERT INTO styles (name) VALUES ('Progressive Metal');
INSERT INTO styles (name) VALUES ('Progressive Trance');
INSERT INTO styles (name) VALUES ('Psy-Trance');
INSERT INTO styles (name) VALUES ('Psychedelic');
INSERT INTO styles (name) VALUES ('Psychedelic Rock');
INSERT INTO styles (name) VALUES ('Psychobilly');
INSERT INTO styles (name) VALUES ('Pub Rock');
INSERT INTO styles (name) VALUES ('Punk');
INSERT INTO styles (name) VALUES ('Qawwali');
INSERT INTO styles (name) VALUES ('Radioplay');
INSERT INTO styles (name) VALUES ('Ragga');
INSERT INTO styles (name) VALUES ('Ragga HipHop');
INSERT INTO styles (name) VALUES ('Ragtime');
INSERT INTO styles (name) VALUES ('Ranchera');
INSERT INTO styles (name) VALUES ('Raï');
INSERT INTO styles (name) VALUES ('Rebetiko');
INSERT INTO styles (name) VALUES ('Reggae');
INSERT INTO styles (name) VALUES ('Reggae Gospel');
INSERT INTO styles (name) VALUES ('Reggae-Pop');
INSERT INTO styles (name) VALUES ('Reggaeton');
INSERT INTO styles (name) VALUES ('Religious');
INSERT INTO styles (name) VALUES ('Renaissance');
INSERT INTO styles (name) VALUES ('Rhythm & Blues');
INSERT INTO styles (name) VALUES ('Rhythmic Noise');
INSERT INTO styles (name) VALUES ('RnB/Swing');
INSERT INTO styles (name) VALUES ('Rock & Roll');
INSERT INTO styles (name) VALUES ('Rock Opera');
INSERT INTO styles (name) VALUES ('Rockabilly');
INSERT INTO styles (name) VALUES ('Rocksteady');
INSERT INTO styles (name) VALUES ('Romantic');
INSERT INTO styles (name) VALUES ('Roots Reggae');
INSERT INTO styles (name) VALUES ('Rumba');
INSERT INTO styles (name) VALUES ('Ryūkōka');
INSERT INTO styles (name) VALUES ('Salsa');
INSERT INTO styles (name) VALUES ('Samba');
INSERT INTO styles (name) VALUES ('Schlager');
INSERT INTO styles (name) VALUES ('Schranz');
INSERT INTO styles (name) VALUES ('Score');
INSERT INTO styles (name) VALUES ('Screamo');
INSERT INTO styles (name) VALUES ('Screw');
INSERT INTO styles (name) VALUES ('Sea Shanties');
INSERT INTO styles (name) VALUES ('Serenade');
INSERT INTO styles (name) VALUES ('Shibuya-Kei');
INSERT INTO styles (name) VALUES ('Shoegaze');
INSERT INTO styles (name) VALUES ('Ska');
INSERT INTO styles (name) VALUES ('Slowcore');
INSERT INTO styles (name) VALUES ('Sludge Metal');
INSERT INTO styles (name) VALUES ('Smooth Jazz');
INSERT INTO styles (name) VALUES ('Soca');
INSERT INTO styles (name) VALUES ('Soft Rock');
INSERT INTO styles (name) VALUES ('Solo');
INSERT INTO styles (name) VALUES ('Son');
INSERT INTO styles (name) VALUES ('Sonata');
INSERT INTO styles (name) VALUES ('Soukous');
INSERT INTO styles (name) VALUES ('Soul');
INSERT INTO styles (name) VALUES ('Soul-Jazz');
INSERT INTO styles (name) VALUES ('Sound Art');
INSERT INTO styles (name) VALUES ('Sound Collage');
INSERT INTO styles (name) VALUES ('Sound Poetry');
INSERT INTO styles (name) VALUES ('Soundtrack');
INSERT INTO styles (name) VALUES ('Southern Rock');
INSERT INTO styles (name) VALUES ('Space Rock');
INSERT INTO styles (name) VALUES ('Space-Age');
INSERT INTO styles (name) VALUES ('Special Effects');
INSERT INTO styles (name) VALUES ('Speech');
INSERT INTO styles (name) VALUES ('Speed Garage');
INSERT INTO styles (name) VALUES ('Speed Metal');
INSERT INTO styles (name) VALUES ('Speedcore');
INSERT INTO styles (name) VALUES ('Spiritual Jazz');
INSERT INTO styles (name) VALUES ('Spirituals');
INSERT INTO styles (name) VALUES ('Spoken Word');
INSERT INTO styles (name) VALUES ('Stoner Rock');
INSERT INTO styles (name) VALUES ('Story');
INSERT INTO styles (name) VALUES ('String Ensemble');
INSERT INTO styles (name) VALUES ('String Instrument');
INSERT INTO styles (name) VALUES ('Sunshine Pop');
INSERT INTO styles (name) VALUES ('Surf');
INSERT INTO styles (name) VALUES ('Swing');
INSERT INTO styles (name) VALUES ('Swingbeat');
INSERT INTO styles (name) VALUES ('Symphonic Metal');
INSERT INTO styles (name) VALUES ('Symphonic Rock');
INSERT INTO styles (name) VALUES ('Symphony');
INSERT INTO styles (name) VALUES ('Synth-pop');
INSERT INTO styles (name) VALUES ('Synthpunk');
INSERT INTO styles (name) VALUES ('Synthwave');
INSERT INTO styles (name) VALUES ('Sámi Music');
INSERT INTO styles (name) VALUES ('Séga');
INSERT INTO styles (name) VALUES ('Tango');
INSERT INTO styles (name) VALUES ('Tech House');
INSERT INTO styles (name) VALUES ('Tech Trance');
INSERT INTO styles (name) VALUES ('Technical Death Metal');
INSERT INTO styles (name) VALUES ('Techno');
INSERT INTO styles (name) VALUES ('Tejano');
INSERT INTO styles (name) VALUES ('Texas Blues');
INSERT INTO styles (name) VALUES ('Theme');
INSERT INTO styles (name) VALUES ('Theme With Variations');
INSERT INTO styles (name) VALUES ('Therapy');
INSERT INTO styles (name) VALUES ('Thrash');
INSERT INTO styles (name) VALUES ('Thug Rap');
INSERT INTO styles (name) VALUES ('Tone Poem');
INSERT INTO styles (name) VALUES ('Trance');
INSERT INTO styles (name) VALUES ('Trap');
INSERT INTO styles (name) VALUES ('Tribal');
INSERT INTO styles (name) VALUES ('Tribal House');
INSERT INTO styles (name) VALUES ('Trip Hop');
INSERT INTO styles (name) VALUES ('Tropical House');
INSERT INTO styles (name) VALUES ('Turntablism');
INSERT INTO styles (name) VALUES ('Twist');
INSERT INTO styles (name) VALUES ('UK Funky');
INSERT INTO styles (name) VALUES ('UK Garage');
INSERT INTO styles (name) VALUES ('UK Street Soul');
INSERT INTO styles (name) VALUES ('Vaporwave');
INSERT INTO styles (name) VALUES ('Video Game Music');
INSERT INTO styles (name) VALUES ('Viking Metal');
INSERT INTO styles (name) VALUES ('Vocal');
INSERT INTO styles (name) VALUES ('Volksmusik');
INSERT INTO styles (name) VALUES ('Western Swing');
INSERT INTO styles (name) VALUES ('Witch House');
INSERT INTO styles (name) VALUES ('Woodwind Instrument');
INSERT INTO styles (name) VALUES ('Yé-Yé');
INSERT INTO styles (name) VALUES ('Zouk');
INSERT INTO genres (name) VALUES ('1');
INSERT INTO genres (name) VALUES ('Blues');
INSERT INTO genres (name) VALUES ('Brass & Military');
INSERT INTO genres (name) VALUES ('Children''s');
INSERT INTO genres (name) VALUES ('Classical');
INSERT INTO genres (name) VALUES ('Electronic');
INSERT INTO genres (name) VALUES ('Folk, World, & Country');
INSERT INTO genres (name) VALUES ('Funk / Soul');
INSERT INTO genres (name) VALUES ('Hip Hop');
INSERT INTO genres (name) VALUES ('Jazz');
INSERT INTO genres (name) VALUES ('Latin');
INSERT INTO genres (name) VALUES ('Non-Music');
INSERT INTO genres (name) VALUES ('Pop');
INSERT INTO genres (name) VALUES ('Reggae');
INSERT INTO genres (name) VALUES ('Rock');
INSERT INTO genres (name) VALUES ('Stage & Screen');
