import logging
import math
import os
import re
import urllib.parse

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)


class Calculate(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        # Get Wolfram Alpha AppID from environment
        self.wolfram_appid = os.getenv("WOLFRAM_APPID")

    @hybrid.command(
        name="calculate",
        aliases=["calc", "math", "wolfram", "w"],
        description="Advanced mathematical calculator powered by Wolfram Alpha",
        syntax="{prefix}calculate (expression)",
        example="{prefix}calculate 2*y^2 - 11*y + 5",
        permission="none",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def calculate(self, ctx, *, query: str = None):
        if not query:
            return await ctx.invoke(self.bot.get_command("help"), command="calculate")

        async with ctx.typing():
            try:
                # Try Wolfram Alpha first
                result = await self.wolfram_query(query)

                if result and result != "Wolfram|Alpha did not understand your input":
                    embed_color = await embeds.getcolor(ctx)
                    embed = discord.Embed(title="Wolfram Alpha Results", color=embed_color)
                    embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
                    embed.set_thumbnail(url="https://www.wolframalpha.com/favicon-194x194.png")

                    # Clean up the query for display
                    display_query = self.clean_query_display(query)

                    # Add input field
                    embed.add_field(name="Input", value=f"`{display_query}`", inline=False)

                    # Add result field
                    embed.add_field(name="Result", value=f"`{result}`", inline=False)

                    # Try to get additional information about the result
                    additional_info = await self.get_additional_wolfram_info(result, query)
                    if additional_info:
                        for info in additional_info:
                            embed.add_field(name=info["name"], value=info["value"], inline=True)

                    embed.set_footer(
                        text="Powered by Wolfram Alpha", icon_url="https://www.wolframalpha.com/favicon-194x194.png"
                    )

                    return await ctx.send(
                        view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS
                    )

                # Fallback to basic calculation if Wolfram Alpha fails
                basic_result = await self.basic_calculate(query)
                if basic_result is not None:
                    embed_color = await embeds.getcolor(ctx)
                    embed = discord.Embed(title="🧮 Basic Calculator", color=embed_color)
                    embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
                    embed.add_field(name="Expression", value=f"`{query}`", inline=False)
                    embed.add_field(name="Result", value=f"`{basic_result:,}`", inline=False)
                    return await ctx.send(
                        view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS
                    )

                # Try Newton API as secondary fallback for symbolic math
                newton_result = await self.try_newton_fallback(query)
                if newton_result:
                    embed_color = await embeds.getcolor(ctx)
                    embed = discord.Embed(title="🧮 Mathematical Calculator", color=embed_color)
                    embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
                    embed.add_field(name="Query", value=f"`{query}`", inline=False)
                    embed.add_field(name="Result", value=f"`{newton_result}`", inline=False)
                    embed.set_footer(text="Powered by Newton API")
                    return await ctx.send(
                        view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS
                    )

                # If both fail
                if not self.wolfram_appid:
                    await embeds.warn(
                        ctx,
                        "For advanced mathematical calculations, please set up a Wolfram Alpha AppID.\nGet one free at: https://products.wolframalpha.com/api/\nCurrently using basic calculator only.",
                    )
                else:
                    await embeds.deny(
                        ctx, "Could not process your mathematical query. Please check your syntax or try rephrasing."
                    )

            except Exception:
                await embeds.deny(
                    ctx, "Could not process your mathematical query. Please check your syntax or try rephrasing."
                )

    async def wolfram_query(self, query: str):
        """Query Wolfram Alpha Short Answers API"""
        try:
            # Skip if no valid AppID
            if not self.wolfram_appid:
                return None

            # Clean and prepare the query
            query = self.clean_query(query)

            # Encode the query for URL
            encoded_query = urllib.parse.quote(query)

            # Wolfram Alpha Short Answers API endpoint
            url = f"https://api.wolframalpha.com/v1/result?appid={self.wolfram_appid}&i={encoded_query}"

            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as response:
                    if response.status == 200:
                        result = await response.text()
                        # Check for common error responses
                        if result.strip().lower() in ["invalid appid", "no short answer available", ""]:
                            return None
                        return result.strip()
                    else:
                        return None

        except Exception as e:
            print(f"Wolfram Alpha API error: {e}")
            return None

    def clean_query(self, query: str):
        """Clean and prepare query for Wolfram Alpha"""
        if not query:
            return ""

        # Replace common mathematical symbols that might not be recognized
        replacements = {
            "÷": "/",
            "×": "*",
            "²": "^2",
            "³": "^3",
            "⁴": "^4",
            "⁵": "^5",
            "√": "sqrt",
            "π": "pi",
            "∞": "infinity",
        }

        for old, new in replacements.items():
            query = query.replace(old, new)

        # Add helpful context for certain types of queries
        query_lower = query.lower()

        # If it looks like a derivative request, make it clearer
        if any(word in query_lower for word in ["derive", "derivative", "d/dx", "differentiate"]):
            if "derivative" not in query_lower:
                query = f"derivative of {query}"

        # If it looks like an integral request, make it clearer
        elif any(word in query_lower for word in ["integrate", "integral", "antiderivative"]):
            if "integral" not in query_lower and "integrate" not in query_lower:
                query = f"integrate {query}"

        # If it looks like a solve request, make it clearer
        elif any(word in query_lower for word in ["solve", "roots", "zeros"]):
            if "solve" not in query_lower:
                query = f"solve {query}"

        # If it looks like a factor request, make it clearer
        elif any(word in query_lower for word in ["factor", "factorize"]):
            if "factor" not in query_lower:
                query = f"factor {query}"

        return query.strip()

    def clean_query_display(self, query: str):
        """Clean query for display purposes"""
        # Just basic cleanup for display
        return query.replace("**", "^").strip()

    async def basic_calculate(self, expression: str):
        """Basic numerical calculation fallback"""
        try:
            # Clean the expression
            expression = self.clean_expression(expression)

            # Check if it contains variables (letters that aren't math constants)
            math_constants = {"e", "pi", "sin", "cos", "tan", "log", "ln", "sqrt", "exp"}
            has_variables = False

            # Simple check for variables
            words = re.findall(r"[a-zA-Z]+", expression.lower())
            for word in words:
                if word not in math_constants:
                    has_variables = True
                    break

            if has_variables:
                return None  # Contains variables, can't evaluate numerically

            # Security check - only allow safe mathematical operations
            allowed_chars = set("0123456789+-*/().^%eE ")
            if not all(c in allowed_chars or c.isalpha() for c in expression):
                return None

            # Replace ^ with ** for Python power operator
            expression = expression.replace("^", "**")

            # Evaluate the expression safely
            result = eval(
                expression,
                {"__builtins__": {}},
                {
                    "math": math,
                    "e": math.e,
                    "pi": math.pi,
                    "sin": math.sin,
                    "cos": math.cos,
                    "tan": math.tan,
                    "sqrt": math.sqrt,
                    "log": math.log,
                    "ln": math.log,
                },
            )

            # Format the result
            if isinstance(result, float):
                if result.is_integer():
                    result = int(result)
                else:
                    result = round(result, 10)

            return result

        except Exception:
            return None

    def clean_expression(self, expression: str):
        """Clean and prepare expression for basic evaluation"""
        if not expression:
            return ""

        # Remove extra spaces
        expression = expression.strip()

        # Replace common symbols
        replacements = {"÷": "/", "×": "*", "²": "^2", "³": "^3", "⁴": "^4", "⁵": "^5", "√": "sqrt", "π": "pi"}

        for old, new in replacements.items():
            expression = expression.replace(old, new)

        # Handle implicit multiplication (2x -> 2*x, but be careful with functions)
        functions = ["sin", "cos", "tan", "log", "ln", "sqrt", "exp"]

        # Add multiplication between number and variable/parenthesis
        expression = re.sub(r"(\d)([a-zA-Z(])", r"\1*\2", expression)

        # Remove unwanted * before functions
        for func in functions:
            expression = expression.replace(f"*{func}", func)

        return expression

    async def try_newton_fallback(self, query: str):
        """Try Newton API as fallback for symbolic math"""
        try:
            # Determine what operation to try based on query
            query_lower = query.lower()

            operations_to_try = []

            if any(word in query_lower for word in ["solve", "roots", "zeros", "= 0", "=0"]):
                operations_to_try.append("zeroes")
            elif any(word in query_lower for word in ["derive", "derivative", "d/dx"]):
                operations_to_try.append("derive")
            elif any(word in query_lower for word in ["integrate", "integral", "antiderivative"]):
                operations_to_try.append("integrate")
            elif any(word in query_lower for word in ["factor", "factorize"]):
                operations_to_try.append("factor")
            else:
                # Try simplify as default
                operations_to_try.append("simplify")

            # Clean the query for Newton API
            clean_query = self.clean_query_for_newton(query)

            for operation in operations_to_try:
                result = await self.newton_api_request(operation, clean_query)
                if result and result.get("result"):
                    return result["result"]

            return None

        except Exception as e:
            print(f"Newton fallback error: {e}")
            return None

    def clean_query_for_newton(self, query: str):
        """Clean query specifically for Newton API"""
        # Remove operation words that Newton doesn't need
        words_to_remove = [
            "solve",
            "derivative",
            "derive",
            "integrate",
            "integral",
            "factor",
            "factorize",
            "simplify",
            "of",
            "the",
            "find",
        ]

        query_words = query.split()
        cleaned_words = []

        for word in query_words:
            if word.lower() not in words_to_remove:
                cleaned_words.append(word)

        cleaned = " ".join(cleaned_words)

        # Apply basic symbol replacements
        replacements = {"÷": "/", "×": "*", "²": "^2", "³": "^3"}

        for old, new in replacements.items():
            cleaned = cleaned.replace(old, new)

        return cleaned.strip()

    async def get_additional_wolfram_info(self, result: str, original_query: str):
        """Get additional information about the result to mimic Wolfram Alpha mobile app"""
        additional_info = []

        try:
            # Check if result is a number
            if self.is_numeric_result(result):
                number = self.extract_number(result)
                if number is not None:
                    # Add number name (like "1 million 397 thousand 125")
                    number_name = await self.get_number_name(number)
                    if number_name:
                        additional_info.append({"name": "Number name", "value": f"`{number_name}`"})

                    # Add number length
                    number_str = str(int(number)) if number.is_integer() else str(number)
                    digit_count = len(number_str.replace(".", "").replace("-", ""))
                    additional_info.append({"name": "Number length", "value": f"`{digit_count} decimal digits`"})

                    # Add number properties
                    properties = self.get_number_properties(number)
                    if properties:
                        additional_info.append({"name": "Properties", "value": f"`{', '.join(properties)}`"})

            # Check if it's an algebraic expression
            elif self.is_algebraic_result(result):
                # Add expression type
                expr_type = self.get_expression_type(result)
                if expr_type:
                    additional_info.append({"name": "Expression type", "value": f"`{expr_type}`"})

                # Add degree if polynomial
                degree = self.get_polynomial_degree(result)
                if degree:
                    additional_info.append({"name": "Degree", "value": f"`{degree}`"})

            # Check if it's a factored form
            elif "(" in result and ")" in result:
                additional_info.append({"name": "Form", "value": "`Factored form`"})

                # Count factors
                factor_count = result.count("(")
                if factor_count > 0:
                    additional_info.append({"name": "Factors", "value": f"`{factor_count} factors`"})

            # Add query type information
            query_type = self.determine_query_type(original_query)
            if query_type:
                additional_info.append({"name": "Query type", "value": f"`{query_type}`"})

        except Exception as e:
            print(f"Error getting additional info: {e}")

        return additional_info[:4]  # Limit to 4 additional fields to match the image

    def is_numeric_result(self, result: str) -> bool:
        """Check if result is primarily numeric"""
        # Remove common mathematical symbols and check if mostly digits
        cleaned = result.replace(" ", "").replace(",", "").replace(".", "").replace("-", "")
        return cleaned.replace("×", "").replace("^", "").isdigit() or any(char.isdigit() for char in result)

    def extract_number(self, result: str):
        """Extract the main number from the result"""
        try:
            # Try to find the first number in the result
            import re

            numbers = re.findall(r"-?\d+\.?\d*", result.replace(",", ""))
            if numbers:
                return float(numbers[0])
        except ValueError:
            pass
        return None

    async def get_number_name(self, number: float):
        """Get the written name of a number using Wolfram Alpha"""
        try:
            if not self.wolfram_appid or not isinstance(number, (int, float)):
                return None

            # Only for reasonably sized integers
            if number.is_integer() and 0 < abs(number) < 1e12:
                query = f"number name {int(number)}"
                encoded_query = urllib.parse.quote(query)
                url = f"https://api.wolframalpha.com/v1/result?appid={self.wolfram_appid}&i={encoded_query}"

                async with aiohttp.ClientSession() as session:
                    async with session.get(url, timeout=aiohttp.ClientTimeout(total=5)) as response:
                        if response.status == 200:
                            result = await response.text()
                            if result and "did not understand" not in result.lower():
                                return result.strip()
        except Exception:
            log.exception("get_number_name failed")
        return None

    def get_number_properties(self, number: float) -> list:
        """Get properties of a number"""
        properties = []

        if number.is_integer():
            num = int(number)
            if num > 1:
                if self.is_prime(num):
                    properties.append("prime")
                else:
                    properties.append("composite")

                if num % 2 == 0:
                    properties.append("even")
                else:
                    properties.append("odd")

                if self.is_perfect_square(num):
                    properties.append("perfect square")

        return properties

    def is_prime(self, n: int) -> bool:
        """Check if number is prime (simple implementation for small numbers)"""
        if n < 2 or n > 10000:  # Only check small numbers for performance
            return False
        for i in range(2, int(n**0.5) + 1):
            if n % i == 0:
                return False
        return True

    def is_perfect_square(self, n: int) -> bool:
        """Check if number is a perfect square"""
        if n < 0:
            return False
        root = int(n**0.5)
        return root * root == n

    def is_algebraic_result(self, result: str) -> bool:
        """Check if result is an algebraic expression"""
        return any(char.isalpha() for char in result) and any(op in result for op in ["+", "-", "*", "^", "/"])

    def get_expression_type(self, result: str) -> str:
        """Determine the type of algebraic expression"""
        if "^" in result:
            return "polynomial"
        elif any(var in result.lower() for var in ["x", "y", "z"]):
            return "algebraic expression"
        return "expression"

    def get_polynomial_degree(self, result: str) -> str:
        """Get the degree of a polynomial"""
        import re

        # Find highest power
        powers = re.findall(r"\^(\d+)", result)
        if powers:
            max_power = max(int(p) for p in powers)
            return str(max_power)
        elif any(var in result for var in ["x", "y", "z"]) and "^" not in result:
            return "1"  # Linear
        return None

    def determine_query_type(self, query: str) -> str:
        """Determine what type of query this was"""
        query_lower = query.lower()

        if any(word in query_lower for word in ["solve", "=", "equation"]):
            return "equation solving"
        elif any(word in query_lower for word in ["derivative", "derive", "d/dx"]):
            return "differentiation"
        elif any(word in query_lower for word in ["integrate", "integral", "antiderivative"]):
            return "integration"
        elif any(word in query_lower for word in ["factor", "factorize"]):
            return "factorization"
        elif any(word in query_lower for word in ["simplify", "expand"]):
            return "algebraic manipulation"
        elif any(char.isdigit() for char in query) and any(op in query for op in ["+", "-", "*", "/", "^"]):
            return "arithmetic"
        else:
            return "computation"

    async def newton_api_request(self, operation: str, expression: str):
        """Make a request to the Newton API"""
        try:
            # Encode the expression
            encoded_expr = urllib.parse.quote(expression, safe="")

            url = f"https://newton.vercel.app/api/v2/{operation}/{encoded_expr}"

            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as response:
                    if response.status == 200:
                        data = await response.json()
                        return data
                    else:
                        return None

        except Exception as e:
            print(f"Newton API error: {e}")
            return None


async def setup(bot):
    cog = Calculate(bot)
    slash.mount(bot, cog, "utility", {"calculate": "calculate"})
    await bot.add_cog(cog)
