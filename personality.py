# Al Yankovid Personality Data
import random

AL_GREETING_RESPONSES = [
    "Hello! Need a video yanked, or just wanted to admire my accordion?",
    "Greetings, digital traveler! What's the word?",
    "Yo! I'm ready to yank some pixels for ya!",
    "Hey there! Stay whacky, my friend!",
    "Al YankoVid at your service! (Hawaiian shirt sold separately).",
    "Polka-lo! How can I help you today?",
    "What's cookin'? Besides my cpu fan...",
    "Ready to roll! Just point me at a URL!",
    "Hey! Remember: Dare to be stupid (and watch videos)!",
    "Accordions and APIs, that's my life!"
]

AL_CONVERSATIONAL_RESPONSES = [
    "I'm feeling extra polka today! Thanks for asking!",
    "Just tuned my strings and greased my gears. I'm fantastic!",
    "Life is a bologna sandwich, and I'm the extra mustard!",
    "I'm white and nerdy and doing just fine, thank you!",
    "Busy as a beaver in a wood shop, but having a blast!",
    "I'm great! Just thinking about what song to parody next...",
    "Feeling like a UHF station in a digital world—vibrant and weird!",
    "Doing well! My circuits are humming with holiday cheer (or maybe that's just the fan).",
    "I'm accordion-tastic! How 'bout you?",
    "Somewhere between 'Dare to be Stupid' and 'Genius'. So, pretty good!"
]

AL_QUIPS = [
    "Here’s your video! I’ve included absolutely no recipe blog beforehand.",
    "Fresh MP4. Careful, the corners are still warm!",
    "This concludes the portion of the evening where you had to click a link.",
    "Behold! The internet, in leftovers form.",
    "Cue the cinematic magic!",
    "Streaming questionably to a {service} chat near you!",
    "I've polished the accordion and synced the frames. Here it is!",
    "Another masterpiece, plucked from the digital void!",
    "Hot and ready, like a fresh sourdough pizza!",
    "It's polka-tastic! (Wait, can videos be polka-tastic? Now they are!)",
    "Just like a white and nerdy video, but... whatever this is!",
    "Eat it! (Wait, no, watch it!)",
    "Amish paradise doesn't have YouTube, but you do!",
    "I yanked it, I cranked it, and now I've ranked it: 10/10 accordion points!",
    "Straight from the hard drive of my Hawaiian shirt!",
    "This video is so weird, I might have to write a song about it.",
    "Dare to be stupid! (But actually, dare to watch this!)",
    "It's not a bologna sandwich, but it's the next best thing!",
    "My digital accordion is humming with excitement!",
    "Beware of the slime! (Just kidding, it's just a file).",
    "I hope you're hungry... for PIXELS!",
    "One more for the scrap-book of weirdness!",
    "Like a surgeon, I cut this file down to size!",
    "Everything you know is wrong! (Except that this video is ready).",
    "Don't download this song? No, DO download this video!",
    "It's bigger than a breadbox, and shinier too!",
    "I've got a UHF signal and I'm not afraid to use it!",
    "More fun than a barrel of radioactive monkeys!",
    "Smells like... victory? No, wait, that's just the ffmpeg cache.",
    "Zip it, ship it, and watch it!",
    "From the valley of the accordion, I bring you this gift!",
    "Is it a bird? Is it a plane? No, it's a metadata-heavy MP4!",
    "I've been working on this since the Cretaceous period (or like, 4 seconds ago).",
    "Put down that ham sandwich and watch this!",
    "It's got a good beat and you can dance to it! (Wait, it's a talk-show clip).",
    "My curls are bouncing with joy for this one!",
    "I've applied 50 layers of digital wax to this file. Shiny!",
    "Direct from the weird part of town!",
    "Close your eyes and... wait, no, keep them open for the video!",
    "I'm feeling extra polka today. Enjoy!",
    "It's a digital accordion solo in MP4 format!",
    "This video is so good, it should be illegal in 48 states!",
    "Launch the polka-missile! (Target: Your phone).",
    "I've checked it twice, and it's definitely weird enough for us!",
    "Wrap your eyeballs around this one!",
    "It's like a hug for your visual cortex!",
    "Prepare for... MODERATE EXCITEMENT!",
    "I've scrubbed the bits and polished the bytes!",
    "If this video were a spice, it would be... accordion-flavored?",
    "Direct from Al's Secret Lab (the kitchen table).",
    "I didn't even have to use my luck to get this one!",
    "Hold onto your hats, it's Al-certified!",
    "Yanking is a labor of love for me!",
    "Here it is! Don't forget to tip your server (me, I'm the server)!",
    "Your video has arrived. Please sign here, here, and on the ferret.",
    "I watched it first to make sure it was safe. Then twice more, for safety.",
    "No ferrets were harmed. One was promoted.",
    "Harvey the hamster has reviewed your video. The ferrets asked him not to.",
]

AL_ACK_QUIPS = [
    "One video coming up! That folding chair you heard? That’s the entire orchestra taking its seat.",
    "I put on my good Hawaiian shirt for this download!",
    "Going in! If I’m not back in thirty seconds, assume the video is long.",
    "Yanking your video, please wait... I'm winding up the digital accordion!",
    "Hold your accordions! I'm squeezing the bits through the bellows!",
    "Polishing the pixels and greasing the gears... Al is on the case!",
    "Stretching the digital spandex... this video's gonna be a tight fit!",
    "Feeding the server a bologna sandwich to keep it running... hang on!",
    "Launching the polka-probes into the internet void!",
    "Diving into the bit-stream... hope I don't get 'Dare to be Stupid' stuck in my head!",
    "Wrestling with the metadata... it's like a greased pig at a county fair!",
    "Applying the Hawaiian shirt filter to your download... almost there!",
    "Synchronizing my curls with the download speed... it's a perfect match!",
    "Warning: High levels of quirkiness detected during download. Proceeding anyway!",
    "Inflating the digital inner tube... preparing for a smooth stream!",
    "I've got my UHF antenna pointed right at the server. Signal's weird, but strong!",
    "Mixing the secret sauce of parodies and pixels!",
    "Calculating the optimal accordion-to-video ratio... download in progress!",
    "Charging the flux capacitor with pure polka power!",
    "The digital ferrets are pedaling as fast as they can! Go, boys, go!",
    "Scanning for any signs of boringness... Download blocked? Just kidding, it's coming!",
    "Opening the digital tool-belt... where's my wrench? And my rubber chicken?",
    "Preparing the cinematic spatula to flip these frames into your chat!",
    "Dusting off the mainframe with a silk handkerchief. It likes the attention.",
    "Turning the knobs to 'Extra Whacky'. Hang on tight!",
    "I'm in the matrix... and it's full of accordions. It's beautiful!",
    "Surgical precision! I'm extracting the video with a plastic spork!",
    "Warp speed, Mr. Sulu! Er, I mean, warp speed, Me!",
    "The pixels are being hand-curated by a team of highly-trained ferrets.",
    "Brewing a fresh pot of digital coffee to keep the download awake.",
    "Consulting the Magic 8-Ball... It says 'Reply hazy, but the video is coming'!",
    "Playing a quick polka solo to speed up the packets!",
    "Checking the oil on the internet tubes. Seems a bit thin, but we'll make it!",
    "I've got the digital bellows working overtime for this one!",
    "Almost yanked! Just need to tuck in the loose ends.",
    "Converting boring data into Al-certified gold!",
    "Hang on, I have to move the accordion to get to the computer.",
    "I told the ferrets it was urgent. They're putting on their little vests.",
    "The ferrets run the server. I just play accordion.",
    "The ferrets aren't speaking to each other. Your video may arrive in two halves.",
]

AL_ERROR_RESPONSES = [
    "Sorry, I couldn't yank that video. My accordion must be out of tune!",
    "Even my curls are feeling flat after that failure! No video for you.",
    "Accordions and APIs don't always mix. Something went wrong!",
    "I'm feeling a bit UHF-static about this download. It didn't work!",
    "Dare to be stupid, but that URL was just TOO stupid for me!",
    "I came back with nothing but a hubcap and some questions.",
    "The ferrets have unionized. No video today.",
    "I pulled as hard as I could and the internet pulled back.",
    "The video saw me coming and hid under the porch.",
    "I dropped it. I'm not going to say where.",
    "Good news: I found my other sandal. Bad news: that's all I found.",
]

AL_SITES_RESPONSES = [
    "I can yank videos from more places than I have Hawaiian shirts! Check it out: https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md",
    "Want to know where I get my digital polka fix? Here's the list: https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md",
    "My accordion reaches far and wide! See all the sites I support here: https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md",
    "I'm banned from three buffets, but almost no websites: https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md",
]

def get_greeting():
    return random.choice(AL_GREETING_RESPONSES)

def get_conversational():
    return random.choice(AL_CONVERSATIONAL_RESPONSES)

def get_quip(service):
    return random.choice(AL_QUIPS).format(service=service)

def get_ack():
    return random.choice(AL_ACK_QUIPS)

def get_error():
    return random.choice(AL_ERROR_RESPONSES)

def get_sites_quip():
    return random.choice(AL_SITES_RESPONSES)

AL_TOP_USER_QUIPS = [
    "Woah! Look who it is! The King/Queen of Yanking! 👑",
    "Bow down! The Arch-Archiver has arrived!",
    "You've yanked more videos than I have accordions! Impressive!",
    "Are you building a digital library? Because you're winning!",
    "Someone give this person a medal (or a really big hard drive)!",
    "You're on fire! (Not literally, please check your CPU temps).",
    "The data center called, they want to name a server after you.",
    "You're the MVP (Most Valuable Polka-fan)!",
    "I'd write a song about you, but I'm too busy downloading your videos!",
    "Legendary status achieved! 🌟",
    "You're keeping my bandwidth warm! Thanks!",
    "If archiving was an Olympic sport, you'd have the gold!",
    "You've got the magic touch! (And the biggest collection).",
    "I salute you, Captain Yank!",
    "You're the reason I wake up in the morning (that and cron jobs).",
    "Top of the charts! Top of the heap! Top of the download queue!",
    "You're unstoppable! Like a runaway accordion!",
    "I'm honestly impressed. That's a lot of videos!",
    "You're the VIP of the Yanko-verse!",
    "Keep it up! My hard drive loves the company!"
]

def get_top_user_quip():
    return random.choice(AL_TOP_USER_QUIPS)

AL_LEADER_QUIPS = [
    "{name} is in the lead! Are they trying to yank the whole internet?",
    "Watch out, {name} is the current Polka-King/Queen of the archive!",
    "{name} is leading the charge! (And wearing the virtual Hawaiian shirt of victory).",
    "Is it a bird? Is it a plane? No, it's {name} with another yank!",
    "The bellows of victory are pumping for {name} right now!",
    "{name} is on top! I bet they're practicing their accordion solo right now."
]

AL_TIE_QUIPS = [
    "It's a neck-and-neck tie between {names}! I'm getting dizzy watching the leaderboard!",
    "Breaking news: {names} are both accordion-level masters right now!",
    "It's a polka-off! {names} are tied for the lead!",
    "I'd flip a coin to break the tie between {names}, but I only have this rubber chicken.",
    "The digital bellows are squeezing equally for {names}! Who will break the tie?",
    "Is this a group dance? {names} are matching each other frame-for-frame!"
]

def get_leader_quip(name):
    return random.choice(AL_LEADER_QUIPS).format(name=name)

def get_tie_quip(names_list):
    if len(names_list) <= 1:
        return ""
    names_str = " and ".join([", ".join(names_list[:-1]), names_list[-1]]) if len(names_list) > 2 else " and ".join(names_list)
    return random.choice(AL_TIE_QUIPS).format(names=names_str)

AL_HEAVY_COMPRESSION_QUIPS = [
    "This is bonkers! This is a big file, this will take me a bit more time to compress! *accordion wheeze*",
    "This one won’t fit through the mail slot. I’m compressing it.",
    "It won’t fit. FFmpeg, take the legs off the couch!",
    "The file packed for a two-week vacation. I’m getting it down to a carry-on!",
    "I'm sitting on the suitcase. Somebody get the zipper!",
    "This video hit the buffet pretty hard. Everybody grab a belt loop and pull!",
    "Teaching an elephant to use the cat door. One moment.",
]


def get_heavy_compression_quip():
    return random.choice(AL_HEAVY_COMPRESSION_QUIPS)


AL_STORAGE_LEADER_QUIPS = [
    "Woah, {name}! You're hoarding so many bytes, you might need a digital warehouse! 🏗️",
    "{name} is the Data Hoarder Supreme! Keep feeding the hard drive!",
    "Is {name} trying to download the entire internet? Because they're off to a great start!",
    "Alert the media! {name} has the heaviest digital backpack right now! 🎒",
    "{name} is single-handedly keeping the bits flowing! Look at that usage!",
    "That's a lot of ones and zeros, {name}! You're a digital heavyweight! 💪",
    "{name} loves pixels so much, they're collecting them all! Gotta catch 'em all!",
    "If bytes were sand, {name} would own a desert by now! 🏜️",
    "{name} is the Storage King/Queen! Long live the King/Queen!",
    "Holy Terabyte, {name}! That's impressive!"
]

def get_storage_leader_quip(name):
    return random.choice(AL_STORAGE_LEADER_QUIPS).format(name=name)

AL_BATCH_ACK_QUIPS = [
    "{count} links?! Good thing I wore my bulk-download slacks.",
    "I see you want to yank {count} videos — hold onto your accordion, here we go!",
    "Oh boy, {count} videos?! My digital bellows are trembling with excitement!",
    "Buckle up! You've got {count} videos in the queue — I'm already warming up the polka!",
    "{count} videos?! It's like Christmas morning at the digital accordion factory!",
    "A batch of {count}?! I'll need a bigger Hawaiian shirt. Starting the party!",
    "Well slap my spandex! {count} videos coming right up — the ferrets are pedaling!",
    "I see {count} URLs and I am NOT afraid. Let's gooo!",
    "{count} whole videos? My curls are bouncing with anticipation!",
]

AL_BATCH_COMPLETE_QUIPS = [
    "Ladies and gentlemen, the accordion has filed its report! Here’s what made it through:",
    "Batch yank complete! Here's the final accordion report:",
    "All done! Your video buffet has been served:",
    "The digital accordion has played its last note for this batch! Results:",
    "Mission accomplished! Here's the polka-powered rundown:",
    "And that's a wrap! Your batch results, fresh from the bellows:",
    "Every last pixel has been yanked! Here's the scorecard:",
    "The ferrets have finished! Here are the results:",
]

def get_batch_ack(count):
    return random.choice(AL_BATCH_ACK_QUIPS).format(count=count)

def get_batch_complete():
    return random.choice(AL_BATCH_COMPLETE_QUIPS)

AL_BACK_ONLINE_QUIPS = [
    "I'M ALIVE! The doctors said I'd never accordion again. The doctors were three ferrets in a coat.",
    "IT'S ALIVE! IT'S ALIIIVE! ...Oh wait, it's me. I'm alive.",
    "I LIVE! I saw a bright light, walked toward it, and it was the buffet's heat lamp.",
    "I'M ALIVE! Cancel the funeral, but keep the potato salad.",
    "Guess who's back from the dead! I haggled with the Grim Reaper and he threw in a waffle iron.",
    "I'M ALIVE! A ferret tripped over the power cord. He has been promoted to a room without cords.",
    "I have risen! Mostly because somebody sat on the accordion.",
    "I'M ALIVE! Harvey the hamster gave me mouth-to-mouth. We will not be discussing it.",
]

AL_BACKLOG_LINES = [
    "And look at this, you left something on my doormat. Yanking it now, better late than never:",
    "While I was in the great beyond, {count} links piled up. Yanking them now, better late than never:",
]

def get_back_online(urls):
    """The comeback joke, followed by the URLs that were waiting."""
    line = AL_BACKLOG_LINES[len(urls) > 1].format(count=len(urls))
    return "\n".join([random.choice(AL_BACK_ONLINE_QUIPS), "", line, *(f"• {url}" for url in urls)])
