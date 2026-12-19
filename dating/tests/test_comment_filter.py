"""What Bond Story comments may not contain, its disguises, and innocent lookalikes."""

from django.test import SimpleTestCase

from dating.services.comment_filter import ABUSE, CONTACT, SEXUAL_CONTENT, check


class CommentFilterTests(SimpleTestCase):
    def assertAll(self, expected, texts):
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(check(text), expected)

    def test_contact_details(self):
        self.assertAll(CONTACT, [
            "08031234567", "call me +234 803 123 4567", "+233 (0) 24-412-3456", "0 8 0 3 1 2 3 4 5 6 7",
            "080.312.345.67", "555-1234", "080-----312-----34567", "0803\n123\n4567",
            "zero eight zero three one two three four five six seven", "zero8zero3one23four567",
            "o8o3l234567", "０８０３１２３４５６７", "0️⃣8️⃣0️⃣3️⃣1️⃣2️⃣3️⃣4️⃣", "٠٨٠٣١٢٣٤٥٦٧", "080❤️312❤️34567",
            "zero eight zero double three four five six", "233 244 123 456", "06 12 34 56 78",
            "ama@example.com", "ama at gmail dot com", "ama @ gmail . com", "https://evil.site/x",
            "www.evil.site", "visit evil.com", "wa.me/233244123456", "bondah.org.evil.com",
        ])

    def test_sexual_language(self):
        self.assertAll(SEXUAL_CONTENT, [
            "sex", "I want SEX", "s e x", "s.e.x", "s3x", "seeeexy", "s*x", "send nudes", "p0rn", "pu$$y", "d!ck",
            "let's hook up", "one-night stand", "suck my toes", "ＳＥＸ", "ѕех", "s\u200bex", "séx", "ngono", "sexo",
            "我们做爱", "सेक्स", "سكس",
        ])

    def test_abuse_and_curse_words(self):
        self.assertAll(ABUSE, [
            "fuck you", "FUUUCKKK", "f.u.c.k", "f u c k", "i f u c k you", "f**k", "f*ck", "fu ck", "sh1t", "$hit",
            "b!tch", "a$$", "@sshole", "f_u_c_k", "you are an idiot", "stupid", "damn", "kill yourself", "Shut up!",
            "you're useless", "mumu", "ashawo", "kwasia", "hijo de puta", "connard", "caralho", "mjinga", "shege",
            "傻逼", "मादरचोद", "يا شرموطة", "coño",
        ])

    def test_innocent_comments_pass(self):
        self.assertAll(None, [
            "", "Love this!", "So true 😍😍", "Congratulations Esi, God bless you", "Class of 2019, Sussex and Scunthorpe",
            "cocktail party in Essex", "a classic analysis", "It's hit me hard", "as good as it gets", "I assume so",
            "Harshit and Akshita look great", "grape juice", "graduated cum laude", "cumin and shiitake",
            "married on 12/12/2026 at 10:30", "2026-12-19", "from 2019 - 2020 - 2021", "1,000,000 likes", "250 000 000",
            "5000000", "50000 - 100000 naira", "100% agree, 10/10 10/10 10/10", "8:30-10:30 or 11:00-12:30",
            "John 3:16 and 1 Corinthians 13:4-8", "4 5 5", "thanks @john.doe", "so sweet.me too", "see https://bondah.org/b/esi",
            "one in a million, two hearts", "*so good*", "kinky hair is beautiful", "I live in London लंडन",
            "ina son ki kuma ina jin dadi", "Ẹ kú oríire", "妈妈的手艺很好", "Je suis très heureux pour vous",
            "Que hermosa pareja", "मुझे यह बहुत पसंद आया", "أحب هذا كثيرا",
        ])
